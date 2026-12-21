(function () {
  var ballot = document.getElementById("ballot");
  if (!ballot) return;
  var status = document.getElementById("status");
  var buttons = ballot.querySelectorAll("button.option");
  var csrf = document.querySelector('meta[name="csrf-token"]').content;

  function show(message, isError) {
    status.textContent = message;
    status.className = isError ? "error" : "";
  }

  buttons.forEach(function (button) {
    button.addEventListener("click", function () {
      buttons.forEach(function (b) { b.disabled = true; });
      fetch("/polls/" + ballot.dataset.pollId + "/vote", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
        body: JSON.stringify({ option_id: Number(button.dataset.optionId) }),
      })
        .then(function (res) {
          return res.json().then(function (body) { return { ok: res.ok, status: res.status, body: body }; });
        })
        .then(function (r) {
          if (r.ok) {
            show("Thanks, your vote was received!", false);
            window.setTimeout(function () { window.location.reload(); }, 700);   // reload to show the results
            return;
          }
          show(r.body.error || "Something went wrong.", true);
          // Already voted / closed / not logged in: voting again cannot work, so keep the buttons off.
          if ([401, 409].indexOf(r.status) === -1) buttons.forEach(function (b) { b.disabled = false; });
        })
        .catch(function () {
          show("Network error. Please try again.", true);
          buttons.forEach(function (b) { b.disabled = false; });
        });
    });
  });
})();
