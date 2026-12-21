"""Voter-facing pages: list polls, view a poll, cast ONE vote per poll."""
import logging

import redis
from flask import Blueprint, abort, g, jsonify, render_template, request, url_for

from . import repo, validators as v
from .context import db, emit, fail, payload, queue
from .security import login_required

log = logging.getLogger("vote.polls")
bp = Blueprint("polls", __name__)


@bp.get("/")
def index():
    uid = g.user["id"] if g.user else None
    with db().tx() as conn:
        polls = repo.list_polls(conn, include_drafts=False, user_id=uid)
    return render_template("index.html", polls=polls)


@bp.get("/polls/<int:poll_id>")
def show_poll(poll_id: int):
    with db().tx() as conn:
        poll = repo.get_poll(conn, poll_id)
        if poll is None or (poll["status"] == "draft" and not (g.user and g.user["role"] == "admin")):
            abort(404)
        voted = bool(g.user) and repo.has_voted(conn, poll_id, g.user["id"])
        show_results = voted or poll["status"] == "closed"
        results = repo.poll_results(conn, poll_id) if show_results else None
    total = sum(r["votes"] for r in results) if results else 0
    return render_template("poll.html", poll=poll, voted=voted, results=results, total=total)


@bp.get("/api/polls/<int:poll_id>")
def poll_json(poll_id: int):
    """Public, read-only description of a published poll (used by the seed script and API clients)."""
    with db().tx() as conn:
        poll = repo.get_poll(conn, poll_id)
    if poll is None or poll["status"] == "draft":
        return jsonify(error="Poll not found."), 404
    return jsonify(id=poll["id"], title=poll["title"], status=poll["status"],
                   options=[{"id": o["id"], "label": o["label"]} for o in poll["options"]])


@bp.post("/polls/<int:poll_id>/vote")
@login_required
def cast_vote(poll_id: int):
    try:
        option_id = v.positive_int(payload().get("option_id"), "option_id")
    except v.ValidationError as exc:
        return jsonify(error=str(exc)), 400

    user_id = g.user["id"]
    with db().tx() as conn:
        poll = repo.get_poll(conn, poll_id)
        if poll is None or poll["status"] == "draft":
            return jsonify(error="Poll not found."), 404
        if poll["status"] != "open":
            return jsonify(error="Voting is closed for this poll."), 409
        if option_id not in {o["id"] for o in poll["options"]}:
            return jsonify(error="That option does not belong to this poll."), 400
        # Atomic "have you voted?" check + record. Two simultaneous clicks: exactly one wins.
        if not repo.claim_ballot(conn, poll_id, user_id):
            return jsonify(error="You have already voted in this poll."), 409

    try:
        vote_id = queue().publish(poll_id, option_id)
    except redis.RedisError:
        log.exception("failed to queue vote", extra={"poll_id": poll_id})
        # Give the ballot back so the user can try again; otherwise they'd be locked out of a vote nobody counted.
        try:
            with db().tx() as conn:
                repo.release_ballot(conn, poll_id, user_id)
        except Exception:
            log.critical("could not release ballot after queue failure", extra={"poll_id": poll_id, "user_id": user_id})
        return jsonify(error="Could not record your vote right now. Please try again."), 503

    # The event says THAT the user voted in this poll, never WHICH option and never the vote_id
    # (either would let anyone with access to the event stream link a person to their choice).
    emit("votes", "vote.cast", subject_type="poll", subject_id=poll_id)
    log.info("vote queued", extra={"vote_id": vote_id, "poll_id": poll_id})
    return jsonify(status="queued", vote_id=vote_id), 202
