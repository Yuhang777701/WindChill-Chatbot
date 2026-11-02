(() => {
  "use strict";
  const base = __WRS_BASE__, local = __LOCAL_BASE__;
  if (location.origin !== new URL(base).origin || location.pathname !== "/Windchill/app/") {
    throw new Error("Connect this helper only from the signed-in Windchill application page.");
  }
  window.wrsChatConnection?.stop();
  const fetchWrs = __WRS_FETCH__;
  const readTree = __TREE_READ__;
  let stopped = false, token = "", activeRequest;
  document.getElementById("wrs-chat-connection")?.remove();
  const banner = document.createElement("p");
  banner.id = "wrs-chat-connection";
  banner.setAttribute("role", "status");
  document.body.append(banner);
  const show = message => { banner.textContent = "WRS chat · " + message; };
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  let ready;
  const connection = {ready: new Promise(resolve => { ready = resolve; }), stop() {
    stopped = true;
    activeRequest?.abort();
    ready({state:"error", message:"This connection attempt was replaced by a newer request."});
    show("Disconnected.");
    if (window.wrsChatConnection === connection) delete window.wrsChatConnection;
  }};
  window.wrsChatConnection = connection;

  async function api(action, body) {
    activeRequest = new AbortController();
    const response = await fetch(local + "/api/browser/" + action, {
      method: "POST", credentials: "omit",
      headers: {"Content-Type": "application/json", ...(token ? {Authorization: "Bearer " + token} : {})},
      body: JSON.stringify(body),
      signal: AbortSignal.any([activeRequest.signal, AbortSignal.timeout(action === "poll" ? 35000 : 15000)])
    });
    if (!response.ok) throw new Error("Local connection HTTP " + response.status);
    return response.json();
  }
  async function execute(job) {
    if (job.operation === "check") {
      const r = await fetch(base + "/servlet/odata/v7/DocMgmt/$metadata", {
        credentials: "same-origin", mode: "same-origin", redirect: "manual", signal: AbortSignal.timeout(20000)
      });
      if (r.type === "opaqueredirect" || r.status === 401) {
        return {error:"Windchill requires company sign-in. Complete SSO/MFA in this tab.", needs_login:true};
      }
      if (r.status === 403) return {error:"Windchill denied WRS access for this account (HTTP 403).", forbidden:true};
      const text = await r.text();
      const authenticated = r.ok && /xml/i.test(r.headers.get("content-type") || "") && /<\w*:?(?:Edmx|Schema)\b/i.test(text);
      if (!authenticated && /html/i.test(r.headers.get("content-type") || "") && /sign.in|login|saml|adfs/i.test(text)) {
        return {error:"Windchill returned a sign-in page instead of WRS metadata.", needs_login:true};
      }
      return authenticated ? {authenticated:true} : {error:"Windchill did not return authenticated WRS metadata (HTTP " + r.status + ")."};
    }
    if (job.operation === "fetch") {
      const url = new URL(job.url);
      if (url.origin !== location.origin || !url.pathname.startsWith("/Windchill/") ||
          (!job.binary && !url.pathname.startsWith("/Windchill/servlet/odata/v7/DocMgmt/Documents"))) {
        throw new Error("The job requested an unsupported read-only source path.");
      }
      return fetchWrs({url:url.href, binary:job.binary === true, limit:20 * 1024 * 1024});
    }
    if (job.operation === "tree") {
      const doc = job.document;
      if (doc.Number !== "ST1126-2" || !/^OR:wt\.doc\.WTDocument:\d+$/.test(doc.ID))
        throw new Error("The tree root is outside this demo's scope.");
      location.hash = "ptc1/tcomp/infoPage?oid=" + encodeURIComponent(doc.ID);
      const deadline = Date.now() + 60000;
      let clicked = false;
      while (Date.now() < deadline && !stopped) {
        if (document.title.includes(doc.Number) && document.title.includes(doc.Version)) {
          const tab = Array.from(document.querySelectorAll("a")).find(a => a.textContent.trim() === "Document Tree");
          if (tab && !clicked) { tab.click(); clicked = true; }
          const result = readTree();
          if (clicked && !result.error) return result;
        }
        await pause(400);
      }
      throw new Error("Document Tree / Latest did not finish loading. No partial scope was returned.");
    }
    throw new Error("Unsupported browser operation.");
  }
  async function run() {
    show("Checking Windchill sign-in…");
    const verification = await execute({operation:"check"});
    if (!verification.authenticated) {
      show(verification.error);
      ready({state:verification.needs_login ? "login_required" : "error", message:verification.error});
      return;
    }
    show("Connecting to the local chatbot…");
    token = (await api("connect", {})).token;
    if (stopped) return;
    show("Connected to 8767. Keep this tab open; files are read only when requested in chat.");
    ready({state:"attached", message:"Windchill page attached; waiting for the chatbot to verify a WRS read."});
    while (!stopped) {
      const {job} = await api("poll", {});
      if (!job) continue;
      let result;
      try { result = await execute(job); }
      catch (error) {
        console.error("WRS read failed:", error.message);
        result = {error:"The signed-in page could not complete the WRS read: " + error.message};
      }
      if (stopped) return;
      await api("result", {id:job.id, result});
    }
  }
  run().catch(error => {
    if (stopped) return;
    stopped = true;
    show("Connection stopped: " + error.message + ". Reconnect this page before continuing.");
    ready({state:"error", message:"Read-only connection failed: " + error.message});
    if (window.wrsChatConnection === connection) delete window.wrsChatConnection;
  });
  return {started:true};
})();
