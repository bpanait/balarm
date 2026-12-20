// Shows the download button and the published file's details, if an app file was published.
(function () {
  "use strict";
  fetch("/download/balarm.json", { cache: "no-store" })
    .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
    .then(function (info) {
      var mb = (info.bytes / 1e6).toFixed(1);
      document.getElementById("details").textContent =
        "Version " + info.version + ", published " + info.published + ", " + mb + " MB. SHA-256: " + info.sha256;
      document.getElementById("download").hidden = false;
    })
    .catch(function () { document.getElementById("none").hidden = false; });
})();
