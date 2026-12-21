(() => {
  const callback = location.href;
  history.replaceState(null, "", location.pathname);
  if (location.origin !== "http://localhost:8080" || !new URL(callback).searchParams.has("state")) return;
  const copy = document.getElementById("copy");
  const timer = setTimeout(() => { copy.hidden = false; }, 2000);
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(callback);
      copy.textContent = "Plak alleen in EMS · Paste only in EMS";
    } catch {
      copy.textContent = "Probeer opnieuw via localhost · Retry via localhost";
    }
  };
  if (!("BroadcastChannel" in window)) return;
  const channel = new BroadcastChannel("ems-tibber-vehicle");
  channel.onmessage = ({ data }) => {
    if (data?.received === new URL(callback).searchParams.get("state")) {
      clearTimeout(timer);
      copy.hidden = true;
      channel.close();
      window.close();
    }
  };
  channel.postMessage(callback);
})();
