/* Smart Bus Optimization — static dashboard.
 *
 * Plain ES5-compatible-ish vanilla JS on purpose: no build step, no bundler,
 * no npm install. Vercel just serves this folder.
 *
 * Talks to the FastAPI service in src/api.py. The base URL comes from
 * config.js (rewritten at build time on Vercel), or from ?api=..., or from
 * localStorage, or from the header input.
 */
(function () {
  "use strict";

  var state = {
    apiBase: "",
    timer: null,
    routeFilter: "",
    map: null,
    markers: {},
    boundsFit: false,
    lastChartData: null,
    routes: [],
    buses: [],
    fallbackMap: false
  };

  var el = function (id) { return document.getElementById(id); };

  /* ------------------------------------------------------------ helpers */

  function trimSlash(s) { return String(s || "").replace(/\/+$/, ""); }

  function esc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function fmt(value, digits) {
    if (value === null || value === undefined || isNaN(value)) return "—";
    return Number(value).toFixed(digits === undefined ? 1 : digits);
  }

  function getJSON(path) {
    return fetch(state.apiBase + path, { headers: { Accept: "application/json" } })
      .then(function (res) {
        if (!res.ok) throw new Error(path + " → HTTP " + res.status);
        return res.json();
      });
  }

  function showBanner(message, isError) {
    var banner = el("banner");
    if (!message) { banner.hidden = true; banner.innerHTML = ""; return; }
    banner.hidden = false;
    banner.innerHTML = message;
    banner.style.borderColor = isError ? "#7f1d1d" : "#1e40af";
    banner.style.background = isError ? "#2a1215" : "#111d3a";
    banner.style.color = isError ? "#fecaca" : "#bfdbfe";
  }

  /* ------------------------------------------------------------- map */

  function initMap() {
    if (typeof L === "undefined") return false;
    state.map = L.map("map").setView([12.966, 77.606], 14);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap contributors"
    }).addTo(state.map);
    return true;
  }

  /* Schematic map drawn as inline SVG. Used when the Leaflet CDN is
     unreachable (offline demo, strict CSP, blocked CDN). Rougher than tiles,
     but the fleet is still legible. */
  function renderFallbackMap() {
    var host = el("map-fallback");
    var points = [];
    state.routes.forEach(function (r) {
      r.stops.forEach(function (s) { points.push([s.lat, s.lon]); });
    });
    state.buses.forEach(function (b) { points.push([b.Latitude, b.Longitude]); });

    if (!points.length) {
      host.innerHTML = '<p class="muted">No route or bus data available.</p>';
      return;
    }

    var lats = points.map(function (p) { return p[0]; });
    var lons = points.map(function (p) { return p[1]; });
    var minLat = Math.min.apply(null, lats), maxLat = Math.max.apply(null, lats);
    var minLon = Math.min.apply(null, lons), maxLon = Math.max.apply(null, lons);
    var padLat = Math.max((maxLat - minLat) * 0.18, 0.002);
    var padLon = Math.max((maxLon - minLon) * 0.18, 0.002);
    minLat -= padLat; maxLat += padLat; minLon -= padLon; maxLon += padLon;

    var W = Math.max(host.clientWidth || 620, 320);
    var H = 380;
    var pad = 26;
    var sx = function (lon) { return pad + ((lon - minLon) / (maxLon - minLon || 1)) * (W - 2 * pad); };
    var sy = function (lat) { return H - pad - ((lat - minLat) / (maxLat - minLat || 1)) * (H - 2 * pad); };

    var svg = ['<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Schematic map of the fleet">'];
    svg.push('<rect x="0" y="0" width="' + W + '" height="' + H + '" fill="#f8fafc" rx="10"/>');

    state.routes.forEach(function (r) {
      var pts = r.stops.map(function (s) { return sx(s.lon) + "," + sy(s.lat); }).join(" ");
      svg.push('<polyline points="' + pts + '" fill="none" stroke="' + esc(r.color) +
        '" stroke-width="3" opacity="0.6" stroke-linejoin="round"/>');
      r.stops.forEach(function (s) {
        svg.push('<circle cx="' + sx(s.lon) + '" cy="' + sy(s.lat) + '" r="3.5" fill="' + esc(r.color) +
          '" stroke="#ffffff" stroke-width="1.5"><title>' + esc(s.stop_name) + "</title></circle>");
      });
    });

    state.buses.forEach(function (b) {
      var cx = sx(b.Longitude), cy = sy(b.Latitude);
      svg.push('<circle cx="' + cx + '" cy="' + cy + '" r="9" fill="' + esc(b.Color) + '" opacity="0.25"/>');
      svg.push('<circle cx="' + cx + '" cy="' + cy + '" r="5" fill="' + esc(b.Color) +
        '" stroke="#fff" stroke-width="2"/>');
      svg.push('<text x="' + cx + '" y="' + (cy - 12) + '" text-anchor="middle" fill="#101828" font-size="11" font-weight="600">' +
        esc(b.BusID) + "</text>");
    });

    svg.push("</svg>");
    host.innerHTML = svg.join("");
  }

  function drawRoutes(routes) {
    state.routes = routes || [];
    if (state.fallbackMap) renderFallbackMap();
    if (!state.map) return;
    var bounds = [];
    routes.forEach(function (route) {
      var latlngs = route.stops.map(function (s) { return [s.lat, s.lon]; });
      L.polyline(latlngs, { color: route.color, weight: 3, opacity: 0.65 }).addTo(state.map);

      route.stops.forEach(function (s, i) {
        L.circleMarker([s.lat, s.lon], {
          radius: 4,
          color: "#ffffff",
          weight: 1,
          fillColor: route.color,
          fillOpacity: 1
        }).bindTooltip(esc(route.name) + " · " + esc(s.stop_name), { direction: "top" })
          .addTo(state.map);
        void i;
      });

      bounds = bounds.concat(latlngs);
    });

    if (bounds.length && !state.boundsFit) {
      state.map.fitBounds(L.latLngBounds(bounds).pad(0.2));
      state.boundsFit = true;
    }
  }

  function updateBuses(buses) {
    state.buses = buses || [];
    if (state.fallbackMap) renderFallbackMap();
    if (!state.map) return;
    var seen = {};

    buses.forEach(function (bus) {
      seen[bus.BusID] = true;
      var icon = L.divIcon({
        className: "",
        html: '<div class="bus-icon" style="background:' + esc(bus.Color) + '">🚌</div>',
        iconSize: [26, 26],
        iconAnchor: [13, 13]
      });

      var popup =
        "<strong>" + esc(bus.BusID) + "</strong><br>" +
        esc(bus.RouteName) + "<br>" +
        "Speed: " + fmt(bus.Speed) + " km/h<br>" +
        "Load: " + fmt(bus.OccupancyPct) + "%<br>" +
        "Heading: " + fmt(bus.HeadingDeg) + "°<br>" +
        "Sim time: " + esc(bus.Timestamp);

      if (state.markers[bus.BusID]) {
        state.markers[bus.BusID].setLatLng([bus.Latitude, bus.Longitude]);
        state.markers[bus.BusID].setIcon(icon);
        state.markers[bus.BusID].setPopupContent(popup);
      } else {
        state.markers[bus.BusID] = L.marker([bus.Latitude, bus.Longitude], { icon: icon })
          .bindPopup(popup)
          .bindTooltip(esc(bus.BusID), { direction: "top" })
          .addTo(state.map);
      }
    });

    Object.keys(state.markers).forEach(function (id) {
      if (!seen[id]) {
        state.map.removeLayer(state.markers[id]);
        delete state.markers[id];
      }
    });
  }

  function renderBusTable(buses) {
    var tbody = el("bus-table").querySelector("tbody");
    if (!buses.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="muted">No buses reporting.</td></tr>';
      return;
    }
    tbody.innerHTML = buses.map(function (b) {
      return "<tr>" +
        "<td><strong>" + esc(b.BusID) + "</strong></td>" +
        "<td>" + esc("R" + b.RouteID) + "</td>" +
        "<td class='num'>" + fmt(b.Speed) + " km/h</td>" +
        "<td class='num'>" + fmt(b.OccupancyPct) + "%</td>" +
        "<td><span class='pill " + (b.Status === "Moving" ? "moving" : "idle") + "'>" +
          esc(b.Status) + "</span></td>" +
        "</tr>";
    }).join("");
  }

  function renderLegend(routes) {
    el("legend").innerHTML = routes.map(function (r) {
      return "<span><i style='background:" + esc(r.color) + "'></i>" + esc(r.name) + "</span>";
    }).join("");
  }

  /* ------------------------------------------------------------ chart */

  function renderDemandChart(points) {
    var host = el("demand-chart");
    var W = Math.max(host.clientWidth || 800, 340);
    var H = 270;
    var pad = { t: 18, r: 18, b: 36, l: 48 };
    var innerW = W - pad.l - pad.r;
    var innerH = H - pad.t - pad.b;
    var n = points.length || 1;

    var maxVal = 10;
    points.forEach(function (p) {
      maxVal = Math.max(maxVal, p.actual || 0, p.predicted || 0);
    });
    var yMax = Math.ceil(maxVal / 20) * 20 || 20;

    var band = innerW / n;
    var xCentre = function (i) { return pad.l + band * i + band / 2; };
    var y = function (v) { return pad.t + innerH - (v / yMax) * innerH; };

    var svg = [];
    svg.push('<svg viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Demand by hour">');

    // Horizontal grid + y-axis labels.
    for (var g = 0; g <= 4; g++) {
      var value = (yMax / 4) * g;
      var gy = y(value);
      svg.push('<line class="grid-line" x1="' + pad.l + '" y1="' + gy + '" x2="' + (W - pad.r) + '" y2="' + gy + '"/>');
      svg.push('<text class="label" x="' + (pad.l - 8) + '" y="' + (gy + 4) + '" text-anchor="end">' + Math.round(value) + "</text>");
    }

    // Bars: actual tickets sold.
    var barW = Math.max(6, Math.min(26, band * 0.55));
    points.forEach(function (p, i) {
      if (p.actual === null || p.actual === undefined) return;
      var h = Math.max(0, (pad.t + innerH) - y(p.actual));
      svg.push(
        '<rect class="bar-actual" x="' + (xCentre(i) - barW / 2) + '" y="' + y(p.actual) +
        '" width="' + barW + '" height="' + h + '" rx="3">' +
        "<title>" + p.hour + ":00 — " + fmt(p.actual) + " sold</title></rect>"
      );
    });

    // Line: model prediction.
    var coords = points.map(function (p, i) { return xCentre(i) + "," + y(p.predicted || 0); });
    svg.push('<polyline class="line-predicted" points="' + coords.join(" ") + '"/>');
    points.forEach(function (p, i) {
      svg.push('<circle class="dot-predicted" cx="' + xCentre(i) + '" cy="' + y(p.predicted || 0) + '" r="3">' +
        "<title>" + p.hour + ":00 — predicted " + fmt(p.predicted) + "</title></circle>");
    });

    // X axis.
    svg.push('<line class="axis" x1="' + pad.l + '" y1="' + (pad.t + innerH) + '" x2="' + (W - pad.r) + '" y2="' + (pad.t + innerH) + '"/>');
    var step = n > 12 ? 2 : 1;
    points.forEach(function (p, i) {
      if (i % step !== 0) return;
      svg.push('<text class="label" x="' + xCentre(i) + '" y="' + (H - pad.b + 20) + '" text-anchor="middle">' +
        String(p.hour).padStart(2, "0") + "</text>");
    });
    svg.push('<text class="label" x="' + (W / 2) + '" y="' + (H - 2) + '" text-anchor="middle">Hour of day</text>"');
    svg.push("</svg>");

    host.innerHTML = svg.join("");
  }

  /* ---------------------------------------------------------- tables */

  function deltaCell(fromValue, toValue, direction) {
    if (!fromValue) return "<td class='num'>—</td>";
    var pct = ((toValue - fromValue) / fromValue) * 100;
    var cls = "num";
    if (direction > 0) cls += pct >= 0 ? " pos" : " neg";
    else if (direction < 0) cls += pct <= 0 ? " pos" : " neg";
    var arrow = pct >= 0 ? "▲" : "▼";
    return "<td class='" + cls + "'>" + arrow + " " + Math.abs(pct).toFixed(1) + "%</td>";
  }

  function renderComparison(comparison) {
    var o = comparison.original;
    var p = comparison.optimized;
    // direction: 1 = higher is better, -1 = lower is better, 0 = neutral (a cost)
    var rows = [
      ["Trips per day", o.trips, p.trips, 0],
      ["Avg headway (min)", o.avg_headway_min, p.avg_headway_min, -1],
      ["Avg passenger wait (min)", o.avg_wait_min, p.avg_wait_min, -1],
      ["Tightest headway (min)", o.min_headway_min, p.min_headway_min, -1],
      ["Seats supplied", o.capacity_supplied, p.capacity_supplied, 0],
      ["Forecast demand (tickets)", o.demand_total, p.demand_total, 0],
      ["Fleet utilisation (%)", o.utilisation_pct, p.utilisation_pct, 1]
    ];

    el("compare-table").querySelector("tbody").innerHTML = rows.map(function (r) {
      return "<tr><td>" + esc(r[0]) + "</td>" +
        "<td class='num'>" + fmt(r[1]) + "</td>" +
        "<td class='num'>" + fmt(r[2]) + "</td>" +
        deltaCell(r[1], r[2], r[3]) + "</tr>";
    }).join("");
  }

  function renderSchedule(payload) {
    var rows = (payload.optimized && payload.optimized.rows) || [];
    el("schedule-meta").textContent =
      payload.optimized.total + " stop-times · " +
      payload.original.total + " in the baseline";

    el("schedule-table").querySelector("tbody").innerHTML = rows.slice(0, 16).map(function (r) {
      var time = String(r.scheduled_time || "").slice(11, 16);
      return "<tr><td>" + esc(r.trip_id) + "</td>" +
        "<td>" + esc(r.stop_name) + "</td>" +
        "<td class='num'>" + esc(time) + "</td>" +
        "<td class='num'>" + fmt(r.headway_min, 0) + "'</td>" +
        "<td class='num'>" + fmt(r.predicted_demand) + "</td></tr>";
    }).join("");
  }

  function renderKpis(kpis) {
    var live = kpis.live || {};
    var s = kpis.schedules || {};
    var o = s.original || {};
    var p = s.optimized || {};

    function note(delta, suffix, invert) {
      if (delta === undefined || delta === null) return "";
      var good = invert ? delta < 0 : delta > 0;
      var cls = delta === 0 ? "" : (good ? "pos" : "neg");
      return "<div class='kpi-note " + cls + "'>" +
        (delta >= 0 ? "▲ " : "▼ ") + Math.abs(delta).toFixed(1) + "% " + suffix + "</div>";
    }

    var cards = [
      { label: "Buses live", value: live.buses_tracked === undefined ? "—" : live.buses_tracked,
        note: "sim " + String(live.simulated_time || "").slice(11, 16) },
      { label: "Avg speed", value: fmt(live.avg_speed) + " <small>km/h</small>", note: "across the fleet" },
      { label: "Avg load", value: fmt(live.avg_occupancy_pct) + "%", note: "of " + (o.trips ? "seats" : "capacity") },
      { label: "Optimised trips", value: p.trips === undefined ? "—" : p.trips,
        note: note(s.deltas && s.deltas.trips_pct, "vs baseline", false) },
      { label: "Avg wait", value: fmt(p.avg_wait_min) + " <small>min</small>",
        note: note(s.deltas && s.deltas.avg_wait_pct, "vs baseline", true) },
      { label: "Utilisation", value: fmt(p.utilisation_pct) + "%",
        note: note(s.deltas && s.deltas.utilisation_pct, "vs baseline", false) }
    ];

    el("kpis").innerHTML = cards.map(function (c) {
      return "<div class='kpi'><div class='kpi-label'>" + esc(c.label) + "</div>" +
        "<div class='kpi-value'>" + c.value + "</div>" +
        "<div class='kpi-note'>" + c.note + "</div></div>";
    }).join("");
  }

  /* ---------------------------------------------------------- refresh */

  function routeQuery() {
    return state.routeFilter ? "?route_id=" + encodeURIComponent(state.routeFilter) : "";
  }

  function refreshLive() {
    return getJSON("/api/state" + routeQuery()).then(function (data) {
      updateBuses(data.buses || []);
      renderBusTable(data.buses || []);
      el("bus-count").textContent = (data.buses || []).length + " tracked";
      el("live-stamp").textContent = "simulated " + (data.simulated_time || "—").replace("T", " ");
      el("foot-status").textContent = "updated " + new Date().toLocaleTimeString();
      showBanner("");
    }).catch(function (err) { showBanner("Live update failed: " + esc(err.message), true); });
  }

  function refreshFull() {
    return Promise.all([
      getJSON("/api/routes"),
      getJSON("/api/kpis"),
      getJSON("/api/demand" + routeQuery()),
      getJSON("/api/schedule?limit=20" + (state.routeFilter ? "&route_id=" + state.routeFilter : ""))
    ]).then(function (results) {
      var routes = results[0].routes || [];
      var kpis = results[1];
      var demand = results[2];
      var schedule = results[3];

      renderLegend(routes);
      drawRoutes(routes);
      renderKpis(kpis);
      renderComparison(schedule.comparison || { original: {}, optimized: {} });
      renderSchedule(schedule);

      var points = (demand.by_route && demand.by_route.length === 1)
        ? demand.by_route[0].points
        : demand.combined;
      state.lastChartData = points;
      renderDemandChart(points);

      var totals = demand.totals || {};
      el("demand-meta").textContent =
        "actual " + fmt(totals.actual, 0) + " · predicted " + fmt(totals.predicted, 0) +
        " · MAE " + (totals.mae === null ? "—" : fmt(totals.mae, 2));

      showBanner("");
    }).catch(function (err) {
      showBanner(
        "Could not reach the API at <code>" + esc(state.apiBase || "(same origin)") + "</code> — " +
        esc(err.message) + ". Set the correct base URL in the header (e.g. https://your-service.onrender.com).",
        true
      );
    });
  }

  function restartTimer() {
    if (state.timer) clearInterval(state.timer);
    var interval = parseInt(el("refresh-select").value, 10);
    if (interval > 0) state.timer = setInterval(refreshLive, interval);
  }

  /* ------------------------------------------------------ admin gate --- */

  // Clicking Admin asks for the password. The password is only ever sent to
  // the server (see auth.js) -- checking it here would be pointless, since
  // this file is public.
  function wireAdminGate() {
    var modal = el("admin-modal");
    var form = el("admin-login-form");
    var input = el("admin-password");
    var errorBox = el("admin-login-error");
    var button = el("admin-unlock");

    function open() {
      modal.hidden = false;
      errorBox.hidden = true;
      input.value = "";
      input.focus();
    }
    function close() {
      modal.hidden = true;
      button.disabled = false;
      button.textContent = "Unlock";
    }

    // Already signed in in this tab? Go straight through.
    el("admin-button").addEventListener("click", function () {
      if (window.SBOAuth.getToken()) {
        window.location.href = "./admin.html";
        return;
      }
      open();
    });

    el("admin-cancel").addEventListener("click", close);
    modal.addEventListener("click", function (e) {
      if (e.target === modal) close();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !modal.hidden) close();
    });

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var password = input.value;
      if (!password) {
        errorBox.textContent = "Enter the admin password.";
        errorBox.hidden = false;
        return;
      }
      button.disabled = true;
      button.textContent = "Checking…";
      errorBox.hidden = true;

      window.SBOAuth.login(state.apiBase, password).then(function (session) {
        window.SBOAuth.setToken(session.token);
        window.location.href = "./admin.html";
      }).catch(function (err) {
        errorBox.textContent = err.message;
        errorBox.hidden = false;
        button.disabled = false;
        button.textContent = "Unlock";
        input.select();
      });
    });
  }

  /* ------------------------------------------------------------- boot */

  function boot() {
    state.apiBase = window.SBOAuth.resolveApiBase();
    var input = el("api-base");
    input.value = state.apiBase;

    var hasMap = initMap();
    if (!hasMap) {
      state.fallbackMap = true;
      el("map").hidden = true;
      var fallback = el("map-fallback");
      fallback.hidden = false;
      fallback.className = "fallback fallback-map";
      fallback.innerHTML =
        '<p class="muted">Map tiles could not load (Leaflet CDN unavailable). ' +
        "Showing a schematic view instead.</p>";
    }

    el("refresh-now").addEventListener("click", function () {
      refreshFull().then(refreshLive);
    });

    el("refresh-select").addEventListener("change", restartTimer);

    el("route-select").addEventListener("change", function (e) {
      state.routeFilter = e.target.value;
      refreshFull().then(refreshLive);
    });

    input.addEventListener("change", function (e) {
      var value = trimSlash(e.target.value);
      localStorage.setItem("sbo.apiBase", value);
      state.apiBase = value;
      refreshFull().then(refreshLive);
    });

    var resizeTimer = null;
    window.addEventListener("resize", function () {
      if (!state.lastChartData) return;
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () { renderDemandChart(state.lastChartData); }, 150);
    });

    wireAdminGate();

    // Populate the route filter, then load everything.
    getJSON("/api/routes").then(function (data) {
      var select = el("route-select");
      (data.routes || []).forEach(function (r) {
        var option = document.createElement("option");
        option.value = r.route_id;
        option.textContent = "R" + r.route_id + " — " + r.name.split("·").pop().trim();
        select.appendChild(option);
      });
    }).catch(function () { /* refreshFull below will surface the error */ });

    refreshFull().then(function () {
      refreshLive();
      restartTimer();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
