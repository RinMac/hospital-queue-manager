/* CareFlow app launcher.
 * The app itself is the clinic's CareFlow web pages, served by the Flask server
 * (python app.py). This screen only remembers WHICH server to open, then hands
 * the whole screen over to it. Reception, doctors and patients all use the one
 * login there, which sends each role to its own tabs.
 */
var KEY = "careflow.serverUrl";

function normalise(raw) {
  var s = (raw || "").trim().replace(/\/+$/, "");
  if (!s) return "";
  if (!/^https?:\/\//i.test(s)) s = "http://" + s;
  // A bare IP address (or localhost) with no port: Flask's default port is 5000.
  if (/^http:\/\/(\d{1,3}(\.\d{1,3}){3}|localhost)$/i.test(s)) s += ":5000";
  return s;
}

function saved() { try { return localStorage.getItem(KEY) || ""; } catch (e) { return ""; } }
function save(url) { try { localStorage.setItem(KEY, url); } catch (e) {} }

// Does anything answer at this address? (5 second limit). "no-cors" because
// the server is another origin; a reply of any kind means it is reachable.
function check(url) {
  var ctrl = new AbortController();
  var timer = setTimeout(function () { ctrl.abort(); }, 5000);
  return fetch(url + "/api/clinic", { mode: "no-cors", signal: ctrl.signal, cache: "no-store" })
    .then(function () { clearTimeout(timer); return true; })
    .catch(function () { clearTimeout(timer); return false; });
}

function open(url) { location.replace(url + "/?source=app"); }
