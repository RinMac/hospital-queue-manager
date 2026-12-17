/* CareFlow shared helpers: API calls, formatting, badges, polling. No framework. */
(function () {
  "use strict";

  // ---- API ------------------------------------------------------------------
  async function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || "GET", headers: {}, credentials: "same-origin" };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    var res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      throw new Error("Can't reach the clinic server. Check the Wi-Fi connection.");
    }
    var data = null;
    try { data = await res.json(); } catch (e) { /* not JSON */ }
    if (res.status === 401 && !opts.noRedirect) {
      location.href = "/login?next=" + encodeURIComponent(location.pathname + location.search);
      throw new Error("Please log in");
    }
    if (!res.ok) {
      var err = new Error((data && data.error) || ("Request failed (" + res.status + ")"));
      err.status = res.status;
      throw err;
    }
    return data;
  }

  // ---- formatting -------------------------------------------------------------
  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function time(iso) {           // "2026-12-20T09:42:05" -> "09:42 AM"
    if (!iso) return "—";
    var d = new Date(iso);
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  function dateLabel(isoDate) {   // "2026-12-20" -> "Dec 20, 2026"
    if (!isoDate) return "—";
    var p = isoDate.split("-");
    var d = new Date(+p[0], +p[1] - 1, +p[2]);
    return d.toLocaleDateString([], { month: "short", day: "2-digit", year: "numeric" });
  }
  function nowLabel() {
    var d = new Date();
    return d.toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" }) +
      " • " + d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  function phone(p) {             // "9820451290" -> "+91 98204 51290"
    if (!p) return "—";
    return p.length === 10 ? "+91 " + p.slice(0, 5) + " " + p.slice(5) : p;
  }
  // The doctor for a token: the assigned one, or on a shared General queue
  // before the call, the on-duty general doctors ("Dr. A or Dr. B").
  function doctorText(t) {
    if (t.doctor_name) return t.doctor_name;
    var names = t.possible_doctors || [];
    if (names.length === 1) return names[0];
    if (names.length > 1) return names.slice(0, -1).join(", ") + " or " + names[names.length - 1];
    return "Next free doctor";
  }
  // Banner for a waiting patient whose doctor is off duty / on break (set by reception)
  function showDoctorNotice(t) {
    var box = document.getElementById("doctor-notice");
    if (!box) return;
    var n = t.doctor_notice;
    box.hidden = !n;
    if (!n) return;
    var off = n.kind === "off";
    box.className = "rounded-lg p-gutter-md flex items-center gap-3 font-label text-label-lg " +
      (off ? "bg-light-emergency-container text-light-on-emergency-container" : "bg-light-waiting-container text-light-on-waiting-container");
    document.getElementById("doctor-notice-icon").textContent = off ? "event_busy" : "coffee";
    document.getElementById("doctor-notice-text").textContent = n.text;
  }
  // Dropdown label for a doctor type: "General: Dr. Sharma, Dr. Iyer",
  // "Paediatrics: Dr. Nair". Doctors who are off today are left out.
  function deptLabel(d) {
    var names = (d.doctors || []).filter(function (x) { return x.status !== "off"; })
      .map(function (x) { return x.name; });
    return d.name + (names.length ? ": " + names.join(", ") : "");
  }
  // Option text for the patient's "See a" dropdown
  function deptOption(d) {
    var on = (d.doctors || []).filter(function (x) { return x.status !== "off"; });
    if (d.shared_queue)
      return d.name + " doctor • " + on.length + " on duty • " + d.waiting_count + " waiting";
    return d.name + " • " + (on.length ? on.map(function (x) { return x.name; }).join(", ") : "off duty") +
      " • " + d.waiting_count + " waiting";
  }
  // One dropdown choice per doctor, except shared (General) queues, which stay one
  // choice because whichever general doctor is free first sees the patient.
  // value is "<department_id>" or "<department_id>:<doctor_id>".
  function queueChoices(deps) {
    var out = [];
    (deps || []).forEach(function (d) {
      var on = (d.doctors || []).filter(function (x) { return x.status !== "off"; });
      if (!on.length) return;
      if (d.shared_queue) {
        out.push({ value: String(d.id), label: deptOption(d), dept: d, doctor: null });
        return;
      }
      on.forEach(function (x) {
        out.push({ value: d.id + ":" + x.id, dept: d, doctor: x,
          label: x.name + " • " + d.name + (x.status === "break" ? " • on break" : "") +
                 " • " + x.waiting_count + " waiting" });
      });
    });
    return out;
  }
  function choiceBody(value) {
    var parts = String(value || "").split(":");
    var body = { department_id: parts[0] };
    if (parts[1]) body.doctor_id = parts[1];
    return body;
  }
  function choiceHtml(c) {
    if (!c) return "";
    if (!c.doctor) return doctorListHtml(c.dept);
    return doctorListHtml({ shared_queue: false, doctors: [c.doctor] });
  }
  // The doctors of the chosen type, with their status, shown under the dropdown
  function doctorListHtml(d) {
    if (!d) return "";
    var rows = (d.doctors || []).map(function (x) {
      return '<li class="flex items-center justify-between gap-2 py-1.5">' +
        '<span class="font-label text-label-md text-light-on-surface">' + esc(x.name) +
        ' <span class="text-light-on-surface-variant">• ' + esc(x.room) + '</span></span>' + doctorStatusBadge(x.status) + '</li>';
    }).join("");
    return '<p class="font-label text-label-sm text-light-on-surface-variant">' +
      (d.shared_queue ? "You join one shared queue: whichever doctor is free first will see you."
: "You join this doctor's own queue: only this doctor will see you.") + '</p>' +
      '<ul class="divide-y divide-light-outline">' + rows + '</ul>';
  }
  function waitText(min) {
    if (min == null) return "—";
    if (min <= 0) return "Now";
    return "~" + min + " Minute" + (min === 1 ? "" : "s");
  }
  function initials(name) {
    return String(name || "?").replace(/^Dr\.?\s*/i, "").split(/\s+/).filter(Boolean)
      .slice(0, 2).map(function (w) { return w[0].toUpperCase(); }).join("");
  }
  function ageGender(t) {
    var parts = [];
    if (t.patient_age != null) parts.push(t.patient_age);
    if (t.patient_gender) parts.push(t.patient_gender);
    return parts.join(" • ") || "—";
  }

  // ---- badges (classes taken from the design) ----------------------------------
  var STATUS = {
    waiting: "bg-light-waiting-container text-light-on-waiting-container",
    called: "bg-light-primary-container text-light-on-primary-container",
    done: "bg-light-success-container text-light-on-success-container",
    skipped: "bg-light-surface-container text-light-on-surface-variant",
  };
  function statusBadge(status) {
    return '<span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full ' +
      (STATUS[status] || STATUS.skipped) + ' font-label text-label-sm">' +
      esc(String(status).toUpperCase()) + "</span>";
  }
  // Token badge; a skipped token that was never called was removed by reception.
  function tokenBadge(t) {
    if (t.status === "skipped" && !t.called_at)
      return '<span class="inline-flex items-center px-2.5 py-1 rounded-full bg-light-surface-container text-light-on-surface-variant font-label text-label-sm">REMOVED</span>';
    return statusBadge(t.status);
  }
  function priorityBadge(priority) {
    if (priority === "emergency")
      return '<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-light-emergency-container text-light-on-emergency-container font-label text-label-sm">EMERGENCY</span>';
    if (priority === "senior")
      return '<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-light-waiting-container text-light-on-waiting-container font-label text-label-sm">SENIOR</span>';
    return "";
  }
  var DOCTOR_STATUS = {
    available: ["Available", "bg-light-success-container text-light-on-success-container"],
    "break": ["On Break", "bg-light-waiting-container text-light-on-waiting-container"],
    off: ["Off Duty", "bg-light-surface-container text-light-on-surface-variant"],
    attending: ["Attending", "bg-light-primary-container text-light-on-primary-container"],
  };
  // attending: the doctor has a patient in the room right now
  function doctorStatusBadge(status, attending) {
    var s = (attending && status !== "off" && DOCTOR_STATUS.attending) || DOCTOR_STATUS[status] || DOCTOR_STATUS.off;
    return '<span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full ' + s[1] +
      ' font-label text-label-sm"><span class="w-1.5 h-1.5 rounded-full bg-current" aria-hidden="true"></span>' +
      s[0] + "</span>";
  }

  // ---- toast -------------------------------------------------------------------
  function toast(message, kind) {
    var box = document.getElementById("cf-toast");
    if (!box) {
      box = document.createElement("div");
      box.id = "cf-toast";
      box.setAttribute("role", "status");
      document.body.appendChild(box);
    }
    box.className = "fixed bottom-4 left-1/2 -translate-x-1/2 z-50 px-4 py-2.5 rounded-lg shadow-sm font-label text-label-md " +
      (kind === "error" ? "bg-light-emergency-container text-light-on-emergency-container"
                        : "bg-light-primary text-light-on-primary");
    box.textContent = message;
    box.hidden = false;
    clearTimeout(box._t);
    box._t = setTimeout(function () { box.hidden = true; }, 3500);
  }

  // ---- polling: run now, then every `ms`, pause while the tab is hidden ----------
  function poll(fn, ms) {
    var timer = null;
    async function tick() {
      try { await fn(); } catch (e) { console.warn(e); }
      timer = setTimeout(tick, ms);
    }
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && timer) { clearTimeout(timer); tick(); }
    });
    tick();
  }

  async function logout() {
    try { await api("/api/logout", { method: "POST", noRedirect: true }); } catch (e) { /* ignore */ }
    location.href = "/login";
  }

  window.CF = {
    api: api, esc: esc, time: time, dateLabel: dateLabel, nowLabel: nowLabel, phone: phone,
    waitText: waitText, doctorText: doctorText, deptOption: deptOption, doctorListHtml: doctorListHtml, queueChoices: queueChoices, choiceBody: choiceBody, choiceHtml: choiceHtml, showDoctorNotice: showDoctorNotice, deptLabel: deptLabel, initials: initials, ageGender: ageGender, statusBadge: statusBadge, tokenBadge: tokenBadge,
    priorityBadge: priorityBadge, doctorStatusBadge: doctorStatusBadge, toast: toast,
    poll: poll, logout: logout,
  };
})();
