/* Shared admin authentication for the dashboard and the admin console.
 *
 * The password is ONLY ever sent to the server -- never compared in the
 * browser. The dashboard is a static file that anyone can read, so a
 * client-side check would be decoration, not security.
 *
 * A successful login returns a signed, short-lived session token which is kept
 * in sessionStorage (this tab, this browsing session) and sent as a bearer
 * header on every admin call.
 */
(function () {
  "use strict";

  var TOKEN_KEY = "sbo.adminToken";

  function trimSlash(s) {
    return String(s || "").replace(/\/+$/, "");
  }

  /** Base URL of the API: ?api=..., then localStorage, then config.js. */
  function resolveApiBase() {
    var params = new URLSearchParams(window.location.search);
    var fromQuery = params.get("api");
    if (fromQuery) {
      localStorage.setItem("sbo.apiBase", fromQuery);
      return trimSlash(fromQuery);
    }
    var stored = localStorage.getItem("sbo.apiBase");
    if (stored) return trimSlash(stored);
    return trimSlash(window.API_BASE_URL || "");
  }

  function getToken() {
    try {
      return sessionStorage.getItem(TOKEN_KEY) || "";
    } catch (e) {
      return ""; // private browsing / storage disabled
    }
  }

  function setToken(token) {
    try {
      sessionStorage.setItem(TOKEN_KEY, token || "");
    } catch (e) {
      /* ignore */
    }
  }

  function clearToken() {
    try {
      sessionStorage.removeItem(TOKEN_KEY);
    } catch (e) {
      /* ignore */
    }
  }

  /**
   * Exchange a password for a session token.
   * Resolves with { token, expires_at, using_default_password }.
   * Rejects with an Error whose message is safe to show the user.
   */
  function login(apiBase, password) {
    return fetch(apiBase + "/api/admin/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ password: password })
    })
      .then(function (res) {
        return res.json().then(function (data) {
          var detail = data && (data.detail || data.message);
          if (!res.ok) {
            if (res.status === 401) throw new Error("Incorrect password.");
            if (res.status === 429) throw new Error("Too many attempts. Wait a few minutes.");
            if (res.status === 503) {
              throw new Error("Admin is disabled: the server has no ADMIN_PASSWORD or ADMIN_TOKEN set.");
            }
            throw new Error(typeof detail === "string" ? detail : "Sign in failed (HTTP " + res.status + ").");
          }
          return data;
        });
      });
  }

  window.SBOAuth = {
    TOKEN_KEY: TOKEN_KEY,
    resolveApiBase: resolveApiBase,
    getToken: getToken,
    setToken: setToken,
    clearToken: clearToken,
    login: login
  };
})();
