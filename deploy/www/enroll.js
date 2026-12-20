// Hands the enrollment details to the app. They are in the URL fragment (after #), which the
// browser never sends to the server, so they stay out of server logs. The app checks them again.
(function () {
  "use strict";
  var fragment = window.location.hash.replace(/^#/, "");
  var params = new URLSearchParams(fragment);
  var id = /^[a-z0-9][a-z0-9-]{1,62}$/;
  var device = params.get("device") || "";
  var complete = /^https:\/\//.test(params.get("server") || "") && id.test(device) &&
    (params.get("secret") || "").length >= 20;

  if (!complete) {
    document.getElementById("broken").hidden = false;
    return;
  }
  // Keep the secret out of the address bar and history from here on.
  history.replaceState(null, "", window.location.pathname);
  document.getElementById("device").textContent = device;
  document.getElementById("open").href = "balarm://enroll?" + fragment;
  document.getElementById("ready").hidden = false;
})();
