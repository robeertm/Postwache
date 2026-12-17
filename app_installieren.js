/* Postwache: "install as app" — one small script for all three pages (5.38.0).
 *
 * Android / desktop Chromium: the browser's `beforeinstallprompt` is caught and the
 * button calls `prompt()`. iPhone / iPad: Apple has no programming interface for
 * this, so the button opens a short guide (Share -> Add to Home Screen).
 *
 * Shown only where it helps: never inside the installed app, never after it was
 * dismissed, on a desktop only when the browser offered the prompt. No banner —
 * it fills the elements marked `data-app-install` (a card in the settings) and
 * nothing else. Texts come from the page's own table `T` (all five languages).
 */
(function(){
  "use strict";
  var MERK = "pw_app_weg";
  var angebot = null;                       // the deferred `beforeinstallprompt` event

  function t(k){
    try{ if(typeof txt === "function") return txt(k); }catch(e){}
    return k;
  }
  function laeuftAlsApp(){
    try{
      if(window.navigator.standalone === true) return true;
      return !!(window.matchMedia && window.matchMedia("(display-mode: standalone)").matches);
    }catch(e){ return false; }
  }
  function istIos(){
    var ua = navigator.userAgent || "";
    if(/iPhone|iPod|iPad/.test(ua)) return true;
    // iPadOS announces itself as a Mac, but has a touch screen
    return /Macintosh/.test(ua) && (navigator.maxTouchPoints || 0) > 1;
  }
  function istIpad(){
    var ua = navigator.userAgent || "";
    return /iPad/.test(ua) || (/Macintosh/.test(ua) && (navigator.maxTouchPoints || 0) > 1);
  }
  function weggeklickt(){
    try{ return localStorage.getItem(MERK) === "1"; }catch(e){ return false; }
  }
  function sichtbar(){
    if(laeuftAlsApp() || weggeklickt()) return false;
    return !!angebot || istIos();
  }

  /* ── styles, once ─────────────────────────────────────────────────────── */
  function stil(){
    if(document.getElementById("appinst_stil")) return;
    var s = document.createElement("style");
    s.id = "appinst_stil";
    s.textContent =
      "[data-app-install][hidden]{display:none!important}" +
      ".appinst-zeile{position:relative;display:flex;align-items:center;gap:.8rem;flex-wrap:wrap;padding-right:40px}" +
      ".appinst-zeile img{width:44px;height:44px;border-radius:10px;flex:0 0 auto}" +
      ".appinst-text{flex:1 1 11rem;min-width:0;display:flex;flex-direction:column;gap:.15rem}" +
      ".appinst-text b{font-size:.95rem}" +
      ".appinst-text span{font-size:.8rem;opacity:.75;line-height:1.35}" +
      ".appinst-knopf,.appinst-weg,.appinst-zu{min-height:44px;cursor:pointer;font:inherit}" +
      ".appinst-weg{position:absolute;top:0;right:-8px;min-width:44px;padding:0;background:transparent;border:0;color:inherit;opacity:.6}" +
      ".appinst-dunkel{position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.62);" +
        "display:flex;align-items:flex-end;justify-content:center}" +
      ".appinst-blatt{box-sizing:border-box;width:100%;max-width:28rem;max-height:92vh;" +
        "overflow:auto;background:var(--karte-voll,var(--grund,#1d1b17));color:var(--text,#f4efe6);" +
        "border:1px solid var(--rand2,rgba(255,255,255,.2));border-radius:1.1rem 1.1rem 0 0;" +
        "padding:1.1rem 1.2rem calc(1.2rem + env(safe-area-inset-bottom,0px))}" +
      "@media(min-width:600px){.appinst-dunkel{align-items:center}" +
        ".appinst-blatt{border-radius:1.1rem}}" +
      ".appinst-blatt h3{margin:.1rem 0 .3rem;font-size:1.1rem}" +
      ".appinst-blatt p{margin:.2rem 0 .8rem;font-size:.85rem;opacity:.75;line-height:1.4}" +
      ".appinst-schritt{display:flex;align-items:center;gap:.8rem;padding:.7rem 0;" +
        "border-top:1px solid var(--rand,rgba(255,255,255,.11))}" +
      ".appinst-nr{flex:0 0 2rem;height:2rem;border-radius:50%;display:flex;align-items:center;" +
        "justify-content:center;background:var(--akzent-fuell,var(--akzent,#e0a458));" +
        "color:var(--akzent-tief,#2a1d0a);font-weight:700}" +
      ".appinst-schritt span.txt{flex:1 1 auto;font-size:.92rem;line-height:1.35}" +
      ".appinst-schritt svg{flex:0 0 auto;width:2rem;height:2rem;color:var(--akzent,#e0a458)}" +
      ".appinst-zu{display:block;width:100%;margin-top:.5rem}";
    document.head.appendChild(s);
  }

  /* ── the iOS guide ────────────────────────────────────────────────────── */
  var SVG_TEILEN = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 15V3"/>' +
    '<path d="M8 7l4-4 4 4"/><path d="M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/></svg>';
  var SVG_PLUS = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="4" width="16" ' +
    'height="16" rx="3"/><path d="M12 8v8M8 12h8"/></svg>';

  function schritt(nr, text, svg){
    var d = document.createElement("div");
    d.className = "appinst-schritt";
    var n = document.createElement("span"); n.className = "appinst-nr"; n.textContent = String(nr);
    var x = document.createElement("span"); x.className = "txt"; x.textContent = text;
    d.appendChild(n); d.appendChild(x);
    if(svg){ var i = document.createElement("span"); i.innerHTML = svg; d.appendChild(i.firstChild); }
    return d;
  }
  function anleitung(){
    stil();
    var dunkel = document.createElement("div");
    dunkel.className = "appinst-dunkel";
    dunkel.setAttribute("role", "dialog");
    dunkel.setAttribute("aria-modal", "true");
    var blatt = document.createElement("div");
    blatt.className = "appinst-blatt";
    var h = document.createElement("h3"); h.textContent = t("app.ios_titel");
    var p = document.createElement("p"); p.textContent = t("app.ios_hilfe");
    blatt.appendChild(h); blatt.appendChild(p);
    blatt.appendChild(schritt(1, t(istIpad() ? "app.ios_1_ipad" : "app.ios_1"), SVG_TEILEN));
    blatt.appendChild(schritt(2, t("app.ios_2"), SVG_PLUS));
    blatt.appendChild(schritt(3, t("app.ios_3"), ""));
    var zu = document.createElement("button");
    zu.className = "appinst-zu"; zu.type = "button"; zu.textContent = t("app.schliessen");
    blatt.appendChild(zu);
    dunkel.appendChild(blatt);
    function schliessen(){
      document.removeEventListener("keydown", taste);
      if(dunkel.parentNode) dunkel.parentNode.removeChild(dunkel);
    }
    function taste(e){ if(e.key === "Escape") schliessen(); }
    zu.addEventListener("click", schliessen);
    dunkel.addEventListener("click", function(e){ if(e.target === dunkel) schliessen(); });
    document.addEventListener("keydown", taste);
    document.body.appendChild(dunkel);
    zu.focus();
  }

  /* ── install ──────────────────────────────────────────────────────────── */
  function installieren(){
    if(angebot){
      var e = angebot;
      angebot = null;                       // an offer can be used once
      try{
        e.prompt();
        var a = e.userChoice;
        if(a && a.then) a.then(function(){ fuellen(); });
      }catch(x){}
      fuellen();
      return;
    }
    if(istIos()) anleitung();
  }
  function wegklicken(){
    try{ localStorage.setItem(MERK, "1"); }catch(e){}
    fuellen();
  }

  /* ── fill every marked element ────────────────────────────────────────── */
  function baue(el){
    stil();
    el.textContent = "";
    var z = document.createElement("div"); z.className = "appinst-zeile";
    var img = document.createElement("img");
    img.src = "/app-icons/icon-192.png"; img.alt = ""; img.width = 44; img.height = 44;
    var tx = document.createElement("div"); tx.className = "appinst-text";
    var b = document.createElement("b"); b.textContent = t("app.titel");
    var s = document.createElement("span"); s.textContent = t("app.hilfe");
    tx.appendChild(b); tx.appendChild(s);
    var k = document.createElement("button");
    k.type = "button"; k.className = "appinst-knopf haupt"; k.textContent = t("app.installieren");
    k.addEventListener("click", installieren);
    var w = document.createElement("button");
    w.type = "button"; w.className = "appinst-weg"; w.textContent = "✕";
    w.title = t("app.nicht_mehr"); w.setAttribute("aria-label", t("app.nicht_mehr"));
    w.addEventListener("click", wegklicken);
    z.appendChild(img); z.appendChild(tx); z.appendChild(k); z.appendChild(w);
    el.appendChild(z);
  }
  function fuellen(wurzel){
    stil();
    var an = sichtbar();
    var liste = (wurzel || document).querySelectorAll("[data-app-install]");
    for(var i = 0; i < liste.length; i++){
      var el = liste[i];
      if(an){ if(!el.firstChild) baue(el); el.hidden = false; }
      else { el.hidden = true; }
    }
  }

  window.addEventListener("beforeinstallprompt", function(e){
    e.preventDefault();                     // keep it for our own button
    angebot = e;
    fuellen();
  });
  window.addEventListener("appinstalled", function(){ angebot = null; fuellen(); });

  if("serviceWorker" in navigator && window.isSecureContext){
    window.addEventListener("load", function(){
      navigator.serviceWorker.register("/sw.js", {scope: "/"}).catch(function(){});
    });
  }
  if(document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", function(){ fuellen(); });
  else fuellen();

  window.PwApp = {fuellen: fuellen, installieren: installieren, anleitung: anleitung,
                  sichtbar: sichtbar, laeuftAlsApp: laeuftAlsApp};
})();
