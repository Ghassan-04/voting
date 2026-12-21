(function () {
  var pollsEl = document.getElementById('polls');
  var totalEl = document.getElementById('total');
  var connEl = document.getElementById('connection');
  var sections = {}; // poll id -> { root, title, status, total, rows: { option id -> {...} } }

  function el(tag, className) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    return node;
  }

  function ensureOption(section, opt, index) {
    if (section.rows[opt.id]) return section.rows[opt.id];
    var row = el('div', 'row');
    var head = el('div', 'head');
    var name = el('span');
    var stats = el('span');
    head.appendChild(name);
    head.appendChild(stats);
    var bar = el('div', 'bar');
    var fill = el('div', 'fill c' + (index % 6));
    bar.appendChild(fill);
    row.appendChild(head);
    row.appendChild(bar);
    section.root.appendChild(row);
    section.rows[opt.id] = { name: name, stats: stats, fill: fill };
    return section.rows[opt.id];
  }

  function ensureSection(poll) {
    if (sections[poll.id]) return sections[poll.id];
    var root = el('section', 'poll');
    var title = el('h2');
    var status = el('p', 'status');
    var total = el('p', 'muted');
    root.appendChild(title);
    root.appendChild(status);
    sections[poll.id] = { root: root, title: title, status: status, total: total, rows: {} };
    root.appendChild(total);
    pollsEl.appendChild(root);
    return sections[poll.id];
  }

  function plural(n) { return n + (n === 1 ? ' vote' : ' votes'); }

  function render(results) {
    var seen = {};
    results.polls.forEach(function (poll) {
      seen[poll.id] = true;
      var section = ensureSection(poll);
      // textContent (never innerHTML) so titles and labels can't inject markup
      section.title.textContent = poll.title;
      section.status.textContent = poll.status;
      section.total.textContent = plural(poll.total);
      poll.options.forEach(function (opt, index) {
        var row = ensureOption(section, opt, index);
        row.name.textContent = opt.label;
        row.stats.textContent = opt.votes + ' (' + opt.percentage.toFixed(1) + '%)';
        row.fill.style.width = opt.percentage + '%';
      });
    });
    Object.keys(sections).forEach(function (id) { // poll deleted or unpublished
      if (!seen[id]) { pollsEl.removeChild(sections[id].root); delete sections[id]; }
    });
    totalEl.textContent = plural(results.total) + ' across all polls';
  }

  // Connect straight over WebSocket (skip the default long-polling handshake).
  var socket = io({ transports: ['websocket'] });
  socket.on('connect', function () {
    connEl.textContent = 'Live';
    connEl.className = 'connection online';
  });
  socket.on('disconnect', function () {
    connEl.textContent = 'Disconnected, reconnecting\u2026';
    connEl.className = 'connection offline';
  });
  socket.on('results', render);
})();
