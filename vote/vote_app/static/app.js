// Site-wide behaviour. Lives in a file (not inline) because the Content-Security-Policy forbids inline scripts.
(function () {
  document.addEventListener("submit", function (event) {
    var message = event.target.getAttribute("data-confirm");
    if (message && !window.confirm(message)) event.preventDefault();
  });
})();
