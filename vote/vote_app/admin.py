"""Admin dashboard: polls, users, statistics, activity monitor. Every route requires role=admin."""
import logging

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import repo, validators as v
from .context import db, emit, payload
from .security import admin_required

log = logging.getLogger("vote.admin")
bp = Blueprint("admin", __name__, url_prefix="/admin")
PER_PAGE = 25


@bp.before_request
@admin_required
def _guard():
    """One guard for the whole blueprint, so a new admin route cannot be added without protection."""
    return None


def _page() -> int:
    try:
        return max(1, int(request.args.get("page", 1)))
    except ValueError:
        return 1


# ================================================================ dashboard
@bp.get("/")
def dashboard():
    with db().tx() as conn:
        stats = repo.overview(conn)
        polls = repo.poll_summaries(conn)
        activity = repo.recent_activity(conn, limit=10)
        pipeline = repo.activity_pipeline_status(conn)
    return render_template("admin/dashboard.html", stats=stats, polls=polls, activity=activity, pipeline=pipeline)


@bp.get("/activity")
def activity():
    page = _page()
    event_type = request.args.get("type", "").strip()[:64]
    with db().tx() as conn:
        events = repo.recent_activity(conn, limit=PER_PAGE + 1, offset=(page - 1) * PER_PAGE, event_type=event_type)
        types = repo.activity_types(conn)
        pipeline = repo.activity_pipeline_status(conn)
    return render_template("admin/activity.html", events=events[:PER_PAGE], has_next=len(events) > PER_PAGE,
                           page=page, event_type=event_type, types=types, pipeline=pipeline)


# ================================================================ polls
@bp.get("/polls")
def polls():
    with db().tx() as conn:
        items = repo.list_polls(conn, include_drafts=True)
    return render_template("admin/polls.html", polls=items)


@bp.route("/polls/new", methods=["GET", "POST"])
def poll_new():
    if request.method == "GET":
        return render_template("admin/poll_form.html", poll=None, form={}, editable_options=True)
    data = payload()
    form = {"title": data.get("title", ""), "description": data.get("description", ""), "options": data.get("options", "")}
    try:
        title = v.poll_title(data.get("title"))
        description = v.poll_description(data.get("description"))
        options = v.poll_options(data.get("options"))
    except v.ValidationError as exc:
        return render_template("admin/poll_form.html", poll=None, form=form, editable_options=True, error=str(exc)), 400
    with db().tx() as conn:
        poll_id = repo.create_poll(conn, title, description, options, g.user["id"])
    emit("admin", "poll.created", subject_type="poll", subject_id=poll_id, data={"title": title, "options": len(options)})
    flash("Poll created as a draft. Open it when you are ready for people to vote.")
    return redirect(url_for("admin.polls"))


@bp.route("/polls/<int:poll_id>/edit", methods=["GET", "POST"])
def poll_edit(poll_id: int):
    with db().tx() as conn:
        poll = repo.get_poll(conn, poll_id)
        if poll is None:
            abort(404)
        has_votes = repo.poll_vote_count(conn, poll_id) > 0
    editable_options = not has_votes          # cast votes point at options, so they are frozen once voting started
    current = "\n".join(o["label"] for o in poll["options"])
    if request.method == "GET":
        return render_template("admin/poll_form.html", poll=poll, editable_options=editable_options,
                               form={"title": poll["title"], "description": poll["description"], "options": current})
    data = payload()
    form = {"title": data.get("title", ""), "description": data.get("description", ""),
            "options": data.get("options", current)}
    try:
        title = v.poll_title(data.get("title"))
        description = v.poll_description(data.get("description"))
        options = v.poll_options(data.get("options")) if editable_options else None
    except v.ValidationError as exc:
        return render_template("admin/poll_form.html", poll=poll, form=form, editable_options=editable_options,
                               error=str(exc)), 400
    with db().tx() as conn:
        repo.update_poll(conn, poll_id, title, description, options)
    emit("admin", "poll.updated", subject_type="poll", subject_id=poll_id, data={"title": title})
    flash("Poll updated.")
    return redirect(url_for("admin.polls"))


def _set_status(poll_id: int, status: str, event: str, message: str):
    with db().tx() as conn:
        poll = repo.get_poll(conn, poll_id)
        if poll is None:
            abort(404)
        repo.set_poll_status(conn, poll_id, status)
    emit("admin", event, subject_type="poll", subject_id=poll_id, data={"title": poll["title"]})
    flash(message)
    return redirect(request.referrer or url_for("admin.polls"))


@bp.post("/polls/<int:poll_id>/open")
def poll_open(poll_id: int):
    return _set_status(poll_id, "open", "poll.opened", "Voting is now open.")


@bp.post("/polls/<int:poll_id>/close")
def poll_close(poll_id: int):
    return _set_status(poll_id, "closed", "poll.closed", "Voting is now closed.")


@bp.post("/polls/<int:poll_id>/delete")
def poll_delete(poll_id: int):
    with db().tx() as conn:
        poll = repo.get_poll(conn, poll_id)
        if poll is None:
            abort(404)
        repo.delete_poll(conn, poll_id)
    emit("admin", "poll.deleted", subject_type="poll", subject_id=poll_id, data={"title": poll["title"]})
    flash(f"Poll '{poll['title']}' and its votes were deleted.")
    return redirect(url_for("admin.polls"))


# ================================================================ users
@bp.get("/users")
def users():
    page = _page()
    search = request.args.get("q", "").strip()[:64]
    with db().tx() as conn:
        items = repo.list_users(conn, search, limit=PER_PAGE, offset=(page - 1) * PER_PAGE)
        total = repo.count_users(conn, search)
    return render_template("admin/users.html", users=items, total=total, page=page, search=search,
                           has_next=page * PER_PAGE < total)


def _change_user(user_id: int, *, status=None, role=None, event: str, message: str):
    """Shared guard rails: an admin cannot lock themselves out or remove the last working admin."""
    if user_id == g.user["id"]:
        flash("You cannot change your own role or status.")
        return redirect(url_for("admin.users"))
    with db().tx() as conn:
        target = repo.get_user(conn, user_id)
        if target is None:
            abort(404)
        removes_admin = target["role"] == "admin" and target["status"] == "active" and (
            status == "suspended" or role == "user")
        if removes_admin and repo.count_active_admins(conn) <= 1:
            flash("That would leave the system without an active administrator.")
            return redirect(url_for("admin.users"))
        if status is not None:
            repo.set_user_status(conn, user_id, status)
        if role is not None:
            repo.set_user_role(conn, user_id, role)
    emit("admin", event, subject_type="user", subject_id=user_id,
         data={"username": target["username"], **({"role": role} if role else {})})
    flash(message.format(username=target["username"]))
    return redirect(request.referrer or url_for("admin.users"))


@bp.post("/users/<int:user_id>/suspend")
def user_suspend(user_id: int):
    return _change_user(user_id, status="suspended", event="user.suspended", message="{username} was suspended.")


@bp.post("/users/<int:user_id>/reactivate")
def user_reactivate(user_id: int):
    return _change_user(user_id, status="active", event="user.reactivated", message="{username} was reactivated.")


@bp.post("/users/<int:user_id>/promote")
def user_promote(user_id: int):
    return _change_user(user_id, role="admin", event="user.role_changed", message="{username} is now an administrator.")


@bp.post("/users/<int:user_id>/demote")
def user_demote(user_id: int):
    return _change_user(user_id, role="user", event="user.role_changed", message="{username} is now a normal user.")
