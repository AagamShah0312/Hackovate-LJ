/* Admin console for the Smart Bus Optimization API.
 *
 * Sign in posts the password to /api/admin/login, which checks it server side
 * against a salted PBKDF2 hash and returns a signed session token. That token
 * is kept in sessionStorage (this tab only) and sent as a bearer header.
 * Nothing secret is written into these static files.
 */
(function () {
  "use strict";

  var state = {
    apiBase: "",
    token: "",
    status: null,
    network: null,
    settings: null
  };

  var el = function (id) { return document.getElementById(id); };

  /* ------------------------------------------------------------ helpers */

  function trimSlash(s) { return String(s || "").replace(/\/+$/, ""); }

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function banner(message, kind) {
    var node = el("banner");
    if (!message) { node.hidden = true; node.innerHTML = ""; return; }
    node.hidden = false;
    node.className = "banner" + (kind ? " " + kind : "");
    node.innerHTML = message;
  }

  function busy(isBusy, message) {
    if (isBusy) banner(esc(message || "Working…"), "ok");
    else banner("");
  }

  /* --------------------------------------------------------------- API */

  function api(path, options) {
    options = options || {};
    var headers = { Accept: "application/json" };
    if (state.token) headers["Authorization"] = "Bearer " + state.token;
    if (options.body !== undefined) headers["Content-Type"] = "application/json";

    return fetch(state.apiBase + path, {
      method: options.method || "GET",
      headers: headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined
    }).then(function (res) {
      if (res.status === 401) {
        window.SBOAuth.clearToken();
        state.token = "";
        showLogin("Your session expired or was rejected. Sign in again.");
        throw new Error("Session expired — sign in again.");
      }
      if (res.status === 503) {
        throw new Error(
          "Admin API is disabled: the server was started without ADMIN_TOKEN set."
        );
      }
      if (res.status === 429) {
        throw new Error("Too many failed attempts. Wait a few minutes and try again.");
      }
      return res.json().then(function (data) {
        if (!res.ok) {
          var detail = (data && (data.detail || data.message)) || ("HTTP " + res.status);
          throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
        }
        return data;
      });
    });
  }

  /* -------------------------------------------------------------- auth */

  function showLogin(message) {
    el("admin-main").hidden = true;
    el("login-panel").hidden = false;
    el("signout").hidden = true;
    if (message) {
      var box = el("login-error");
      box.textContent = message;
      box.hidden = false;
    }
    el("login-password").focus();
  }

  function showAdmin() {
    el("login-panel").hidden = true;
    el("admin-main").hidden = false;
    el("signout").hidden = false;
    el("login-error").hidden = true;
    el("login-password").value = "";
  }

  // Exchanging the password for a session token. Server side check.
  function signIn(password) {
    return window.SBOAuth.login(state.apiBase, password).then(function (session) {
      window.SBOAuth.setToken(session.token);
      state.token = session.token;
      return session;
    });
  }

  function connect() {
    state.token = window.SBOAuth.getToken();
    if (!state.token) { showLogin(); return Promise.resolve(); }
    return api("/api/admin/status")
      .then(function (status) {
        state.status = status;
        showAdmin();
        return loadAll();
      })
      .catch(function (err) {
        // showLogin() has already run for a 401; for anything else surface it.
        banner(esc(err.message), "");
      });
  }

  function loadAll() {
    return Promise.all([
      api("/api/admin/status"),
      api("/api/admin/network"),
      api("/api/admin/settings")
    ]).then(function (results) {
      state.status = results[0];
      state.network = results[1];
      state.settings = results[2];
      renderAll();
      banner("");
    }).catch(function (err) {
      banner(esc(err.message), "");
    });
  }

  /* ------------------------------------------------------------ render */

  function renderAll() {
    renderStatus();
    renderBuses();
    renderRoutes();
    renderSettings();
    el("foot-status").textContent = "updated " + new Date().toLocaleTimeString();
  }

  function renderStatus() {
    var s = state.status || {};
    el("status-line").textContent =
      s.routes + " routes · " + s.stops + " stops · " + s.buses + " buses";

    var warnings = s.warnings || [];
    el("warnings").innerHTML = warnings.length
      ? '<div class="warnings-box"><strong>Security warnings</strong><ul>' +
        warnings.map(function (w) { return "<li>" + esc(w) + "</li>"; }).join("") +
        "</ul></div>"
      : "";

    // The default password is public knowledge -- make that unmissable.
    var stateEl = el("password-state");
    if (s.using_default_password) {
      stateEl.className = "warnings-box";
      stateEl.innerHTML =
        "<strong>You are still using the default password.</strong> " +
        "Anyone who has read this project's README can sign in. Change it below.";
    } else {
      stateEl.className = "hint";
      stateEl.textContent = "A custom password is set. Sessions expire after 12 hours.";
    }
  }

  function renderBuses() {
    var net = state.network || { buses: [], routes: [] };
    var tbody = el("bus-table").querySelector("tbody");

    tbody.innerHTML = net.buses.map(function (b) {
      var options = net.routes.map(function (r) {
        return '<option value="' + esc(r.route_id) + '"' +
          (r.route_id === b.route_id ? " selected" : "") + ">R" + esc(r.route_id) + "</option>";
      }).join("");

      return "<tr>" +
        '<td><strong>' + esc(b.bus_id) + "</strong></td>" +
        '<td><select class="bus-route" data-bus="' + esc(b.bus_id) + '">' + options + "</select></td>" +
        "<td>" + (b.synthetic ? "synthetic" : "imported") + "</td>" +
        "<td>" + (b.has_track ? "✓" : '<span class="neg">missing</span>') + "</td>" +
        '<td><button class="btn btn-sm btn-danger bus-delete" data-bus="' + esc(b.bus_id) + '">Remove</button></td>' +
        "</tr>";
    }).join("");

    el("bus-count").textContent = net.buses.length + " in fleet";

    var routeSelect = el("new-bus-route");
    routeSelect.innerHTML = net.routes.map(function (r) {
      return '<option value="' + esc(r.route_id) + '">R' + esc(r.route_id) + " · " + esc(r.name) + "</option>";
    }).join("");

    // Wire row controls.
    Array.prototype.forEach.call(tbody.querySelectorAll(".bus-delete"), function (btn) {
      btn.addEventListener("click", function () {
        var busId = btn.getAttribute("data-bus");
        if (!window.confirm("Remove bus " + busId + " and all of its GPS history?")) return;
        busy(true, "Removing " + busId + "…");
        api("/api/admin/buses/" + encodeURIComponent(busId), { method: "DELETE" })
          .then(function () { return loadAll(); })
          .then(function () { banner("Removed bus " + esc(busId) + ".", "ok"); })
          .catch(function (err) { banner(esc(err.message), ""); });
      });
    });

    Array.prototype.forEach.call(tbody.querySelectorAll(".bus-route"), function (sel) {
      sel.addEventListener("change", function () {
        var busId = sel.getAttribute("data-bus");
        busy(true, "Moving " + busId + "…");
        api("/api/admin/buses/" + encodeURIComponent(busId), {
          method: "PATCH",
          body: { route_id: parseInt(sel.value, 10) }
        })
          .then(function () { return loadAll(); })
          .then(function () { banner("Moved " + esc(busId) + " to route " + esc(sel.value) + ".", "ok"); })
          .catch(function (err) { banner(esc(err.message), ""); });
      });
    });
  }

  function renderRoutes() {
    var net = state.network || { routes: [] };
    var host = el("routes-editor");

    host.innerHTML = net.routes.map(function (route) {
      var stops = (route.stops || []).map(function (stop, index) {
        return "<tr data-stop=\"" + esc(stop.stop_id) + "\">" +
          '<td class="col-name"><input class="stop-name" type="text" value="' + esc(stop.stop_name) + '" /></td>' +
          '<td class="col-num"><input class="stop-lat" type="number" step="0.0001" value="' + esc(stop.lat) + '" /></td>' +
          '<td class="col-num"><input class="stop-lon" type="number" step="0.0001" value="' + esc(stop.lon) + '" /></td>' +
          "<td>" + esc(stop.stop_id) + "</td>" +
          '<td class="col-actions">' +
            '<button class="btn btn-sm stop-up" title="Move up"' + (index === 0 ? " disabled" : "") + ">↑</button> " +
            '<button class="btn btn-sm stop-down" title="Move down"' +
              (index === (route.stops || []).length - 1 ? " disabled" : "") + ">↓</button> " +
            '<button class="btn btn-sm btn-danger stop-del" title="Delete stop">✕</button>' +
          "</td></tr>";
      }).join("");

      return '<div class="route-block" data-route="' + esc(route.route_id) + '">' +
        '<div class="route-head">' +
          '<div class="route-title">' +
            '<i class="route-swatch" style="background:' + esc(route.color) + '"></i>' +
            '<input class="route-name-input" type="text" value="' + esc(route.name) + '" />' +
            '<input class="route-color-input" type="color" value="' + esc(route.color) + '" />' +
          "</div>" +
          '<div class="route-actions">' +
            '<button class="btn btn-sm route-save">Save name</button>' +
            '<button class="btn btn-sm btn-danger route-delete">Delete route</button>' +
          "</div>" +
        "</div>" +
        '<div class="table-scroll"><table class="data-table stop-table"><thead><tr>' +
          "<th>Stop</th><th>Lat</th><th>Lon</th><th>Id</th><th></th>" +
        "</tr></thead><tbody>" + stops + "</tbody></table></div>" +
        '<div class="route-actions" style="margin-top:10px">' +
          '<button class="btn btn-sm stop-add">+ Add stop</button>' +
          '<button class="btn btn-sm btn-primary path-save">Save path</button>' +
          '<button class="btn btn-sm tracks-regen">Regenerate bus tracks</button>' +
        "</div>" +
      "</div>";
    }).join("");

    wireRouteBlocks();
  }

  function readStopsFrom(block) {
    return Array.prototype.map.call(block.querySelectorAll("tbody tr"), function (tr) {
      return {
        stop_id: tr.getAttribute("data-stop"),
        stop_name: tr.querySelector(".stop-name").value,
        lat: parseFloat(tr.querySelector(".stop-lat").value),
        lon: parseFloat(tr.querySelector(".stop-lon").value)
      };
    });
  }

  function wireRouteBlocks() {
    Array.prototype.forEach.call(document.querySelectorAll(".route-block"), function (block) {
      var routeId = block.getAttribute("data-route");

      block.querySelector(".route-save").addEventListener("click", function () {
        var name = block.querySelector(".route-name-input").value;
        var color = block.querySelector(".route-color-input").value;
        busy(true, "Saving route…");
        api("/api/admin/routes/" + encodeURIComponent(routeId), {
          method: "PATCH", body: { name: name, color: color }
        })
          .then(function () { return loadAll(); })
          .then(function () { banner("Route saved.", "ok"); })
          .catch(function (err) { banner(esc(err.message), ""); });
      });

      block.querySelector(".route-delete").addEventListener("click", function () {
        if (!window.confirm("Delete route " + routeId + ", its buses and its ticket history?")) return;
        busy(true, "Deleting route…");
        api("/api/admin/routes/" + encodeURIComponent(routeId), { method: "DELETE" })
          .then(function () { return loadAll(); })
          .then(function () { banner("Route " + esc(routeId) + " deleted.", "ok"); })
          .catch(function (err) { banner(esc(err.message), ""); });
      });

      block.querySelector(".stop-add").addEventListener("click", function () {
        var stops = readStopsFrom(block);
        var last = stops[stops.length - 1] || { lat: 12.96, lon: 77.60 };
        var nextId = "R" + routeId + "S" + (stops.length + 1);
        while (stops.some(function (s) { return s.stop_id === nextId; })) {
          nextId = nextId + "n";
        }
        stops.push({
          stop_id: nextId,
          stop_name: "New stop",
          lat: Math.round((last.lat + 0.002) * 10000) / 10000,
          lon: Math.round((last.lon + 0.002) * 10000) / 10000
        });
        busy(true, "Adding stop…");
        api("/api/admin/routes/" + encodeURIComponent(routeId) + "/stops", {
          method: "PUT", body: { stops: stops }
        })
          .then(function () { return loadAll(); })
          .then(function () { banner("Stop added.", "ok"); })
          .catch(function (err) { banner(esc(err.message), ""); });
      });

      block.querySelector(".path-save").addEventListener("click", function () {
        busy(true, "Saving path…");
        api("/api/admin/routes/" + encodeURIComponent(routeId) + "/stops", {
          method: "PUT", body: { stops: readStopsFrom(block) }
        })
          .then(function () { return loadAll(); })
          .then(function () { banner("Path saved. Rebuild to update the timetable.", "ok"); })
          .catch(function (err) { banner(esc(err.message), ""); });
      });

      block.querySelector(".tracks-regen").addEventListener("click", function () {
        busy(true, "Regenerating tracks…");
        api("/api/admin/routes/" + encodeURIComponent(routeId) + "/regenerate-tracks",
            { method: "POST", body: {} })
          .then(function (res) {
            return loadAll().then(function () {
              banner("Regenerated tracks for " + (res.regenerated || 0) + " bus(es).", "ok");
            });
          })
          .catch(function (err) { banner(esc(err.message), ""); });
      });

      Array.prototype.forEach.call(block.querySelectorAll(".stop-del"), function (btn) {
        btn.addEventListener("click", function () {
          var tr = btn.closest("tr");
          var stopId = tr.getAttribute("data-stop");
          var stops = readStopsFrom(block).filter(function (s) { return s.stop_id !== stopId; });
          if (!stops.length) { banner("A route needs at least one stop.", ""); return; }
          busy(true, "Removing stop…");
          api("/api/admin/routes/" + encodeURIComponent(routeId) + "/stops", {
            method: "PUT", body: { stops: stops }
          })
            .then(function () { return loadAll(); })
            .then(function () { banner("Stop removed.", "ok"); })
            .catch(function (err) { banner(esc(err.message), ""); });
        });
      });

      function move(direction) {
        return function () {
          var tr = this.closest("tr");
          var stops = readStopsFrom(block);
          var index = Array.prototype.indexOf.call(block.querySelectorAll("tbody tr"), tr);
          var target = index + direction;
          if (target < 0 || target >= stops.length) return;
          var moved = stops.splice(index, 1)[0];
          stops.splice(target, 0, moved);
          busy(true, "Reordering…");
          api("/api/admin/routes/" + encodeURIComponent(routeId) + "/stops", {
            method: "PUT", body: { stops: stops }
          })
            .then(function () { return loadAll(); })
            .then(function () { banner("Path reordered.", "ok"); })
            .catch(function (err) { banner(esc(err.message), ""); });
        };
      }

      Array.prototype.forEach.call(block.querySelectorAll(".stop-up"), function (b) {
        b.addEventListener("click", move(-1));
      });
      Array.prototype.forEach.call(block.querySelectorAll(".stop-down"), function (b) {
        b.addEventListener("click", move(1));
      });
    });
  }

  function renderSettings() {
    var data = state.settings || { settings: {}, ranges: {} };
    var labels = {
      service_start_hour: "Service starts (hour)",
      service_end_hour: "Service ends (hour)",
      base_headway_min: "Baseline headway (min)",
      min_headway_min: "Minimum headway (min)",
      max_headway_min: "Maximum headway (min)",
      stop_travel_min: "Travel time between stops (min)",
      bus_capacity: "Seats per bus",
      sim_speed: "Simulation speed multiplier"
    };

    el("settings-form").innerHTML = Object.keys(labels).map(function (key) {
      var range = data.ranges[key] || {};
      return '<div class="setting-field">' +
        "<label>" + esc(labels[key]) + "</label>" +
        '<input type="number" step="any" data-setting="' + esc(key) + '" value="' +
          esc(data.settings[key]) + '" />' +
        '<div class="range">allowed ' + esc(range.min) + " – " + esc(range.max) + "</div>" +
        "</div>";
    }).join("");
  }

  /* ------------------------------------------------------------- boot */

  function boot() {
    state.apiBase = window.SBOAuth.resolveApiBase();
    el("api-base").value = state.apiBase;

    // --- sign in -------------------------------------------------------
    el("login-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var password = el("login-password").value;
      var button = el("login-submit");
      var errorBox = el("login-error");
      if (!password) {
        errorBox.textContent = "Enter the admin password.";
        errorBox.hidden = false;
        return;
      }
      button.disabled = true;
      button.textContent = "Checking…";
      errorBox.hidden = true;

      signIn(password).then(function () {
        button.disabled = false;
        button.textContent = "Unlock";
        return connect();
      }).catch(function (err) {
        button.disabled = false;
        button.textContent = "Unlock";
        errorBox.textContent = err.message;
        errorBox.hidden = false;
        el("login-password").select();
      });
    });

    el("signout").addEventListener("click", function () {
      window.SBOAuth.clearToken();
      state.token = "";
      state.status = state.network = state.settings = null;
      banner("");
      showLogin();
    });

    // --- change password ------------------------------------------------
    el("password-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var current = el("current-password").value;
      var next = el("new-password").value;
      var confirm = el("confirm-password").value;
      var button = el("password-submit");

      if (next !== confirm) { banner("New passwords do not match.", ""); return; }
      if (next.length < 8) { banner("New password must be at least 8 characters.", ""); return; }

      button.disabled = true;
      busy(true, "Changing password…");
      api("/api/admin/change-password", {
        method: "POST",
        body: { current_password: current, new_password: next }
      })
        .then(function (res) {
          el("current-password").value = "";
          el("new-password").value = "";
          el("confirm-password").value = "";
          button.disabled = false;
          return loadAll().then(function () {
            banner(
              res.using_default_password
                ? "Password changed, but it is still the default — pick something unique."
                : "Password changed.",
              res.using_default_password ? "warn" : "ok"
            );
          });
        })
        .catch(function (err) {
          button.disabled = false;
          banner(esc(err.message), "");
        });
    });

    el("api-base").addEventListener("change", function (e) {
      var value = trimSlash(e.target.value);
      localStorage.setItem("sbo.apiBase", value);
      state.apiBase = value;
    });

    el("refresh-network").addEventListener("click", function () {
      busy(true, "Reloading…");
      loadAll();
    });

    el("add-bus-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var busId = el("new-bus-id").value.trim();
      var routeId = parseInt(el("new-bus-route").value, 10);
      if (!busId) return;
      busy(true, "Adding bus…");
      api("/api/admin/buses", { method: "POST", body: { bus_id: busId, route_id: routeId } })
        .then(function () {
          el("new-bus-id").value = "";
          return loadAll();
        })
        .then(function () { banner("Bus " + esc(busId) + " added.", "ok"); })
        .catch(function (err) { banner(esc(err.message), ""); });
    });

    el("add-route-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var name = el("new-route-name").value.trim();
      var color = el("new-route-color").value;
      if (!name) return;
      busy(true, "Adding route…");
      api("/api/admin/routes", { method: "POST", body: { name: name, color: color } })
        .then(function () {
          el("new-route-name").value = "";
          return loadAll();
        })
        .then(function () { banner("Route added. Add at least 2 stops before adding buses.", "ok"); })
        .catch(function (err) { banner(esc(err.message), ""); });
    });

    el("save-settings").addEventListener("click", function () {
      var patch = {};
      Array.prototype.forEach.call(
        el("settings-form").querySelectorAll("input[data-setting]"),
        function (input) {
          patch[input.getAttribute("data-setting")] = parseFloat(input.value);
        }
      );
      busy(true, "Saving timings…");
      api("/api/admin/settings", { method: "PATCH", body: patch })
        .then(function () { return loadAll(); })
        .then(function () { banner("Timings saved. Press Rebuild to regenerate schedules.", "ok"); })
        .catch(function (err) { banner(esc(err.message), ""); });
    });

    el("rebuild").addEventListener("click", function () {
      busy(true, "Rebuilding…");
      api("/api/admin/rebuild", { method: "POST", body: {} })
        .then(function (res) {
          var out = el("rebuild-output");
          out.hidden = false;
          var c = res.comparison || {};
          out.textContent =
            "predictions:        " + res.predictions + "\n" +
            "baseline stop-times " + res.original_stop_times + "\n" +
            "optimised stop-times " + res.optimized_stop_times + "\n\n" +
            JSON.stringify(c, null, 2);
          return loadAll();
        })
        .then(function () { banner("Rebuild complete.", "ok"); })
        .catch(function (err) { banner(esc(err.message), ""); });
    });

    // Resume a session already open in this tab, if it is still valid.
    connect();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
