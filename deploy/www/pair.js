// Hands a one-time invitation to the app. It is in the URL fragment (after #), which the
// browser never sends to the server, so it stays out of server logs. The app checks it again.
(function () {
  "use strict";
  var fragment = window.location.hash.replace(/^#/, "");
  var params = new URLSearchParams(fragment);
  var complete = /^https:\/\//.test(params.get("server") || "") &&
    /^[A-Za-z0-9_-]{16,64}$/.test(params.get("code") || "");

  if (!complete) {
    document.getElementById("broken").hidden = false;
    return;
  }
  // Keep the code out of the address bar and history from here on.
  history.replaceState(null, "", window.location.pathname);
  document.getElementById("open").href = "balarm://pair?" + fragment;
  document.getElementById("ready").hidden = false;
})();
