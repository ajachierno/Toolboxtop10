"""Home-page "missing something?" request form.

A button opens a small dialog with a free-text box (500 characters max) and a
required email. Submissions POST to the site-requests Cloudflare Worker, which
emails Adam from the site's admin@ address and pushes a notification to his
phone. Nothing renders until site.json has a "request_endpoint".

The same file lives in the ThemisReviews and ToolboxTop10 repos; keep them in sync.
"""
import html
import json

MAX_LEN = 500


def render(endpoint, heading, sub, placeholder):
    if not endpoint:
        return ""
    e = html.escape
    cfg = json.dumps({"endpoint": endpoint, "max": MAX_LEN}).replace("</", "<\\/")
    return f"""
  <section class="req-box" aria-labelledby="req-head">
    <h2 id="req-head">{e(heading)}</h2>
    <p class="group-sub">{e(sub)}</p>
    <button type="button" class="btn" id="req-open" hidden>Request it here</button>
    <noscript><p class="group-sub">The request form needs JavaScript turned on.</p></noscript>
  </section>
  <dialog id="req-dlg" class="req-dlg" aria-labelledby="req-title">
    <form id="req-form" novalidate>
      <h2 id="req-title">{e(heading)}</h2>
      <label for="req-text">What should we add?</label>
      <textarea id="req-text" name="request" maxlength="{MAX_LEN}" rows="5" required placeholder="{e(placeholder)}"></textarea>
      <div class="req-count"><span id="req-n">0</span>/{MAX_LEN}</div>
      <label for="req-email">Your email, so we can tell you when it&rsquo;s added</label>
      <input id="req-email" name="email" type="email" required autocomplete="email" aria-describedby="req-use req-msg" maxlength="254" placeholder="you@example.com">
      <p class="req-use" id="req-use">We only use it to email you about this request. No newsletter. See our <a href="privacy.html#request-form">privacy policy</a>.</p>
      <div class="req-hp" aria-hidden="true"><label>Leave this empty <input name="website" tabindex="-1" autocomplete="off"></label></div>
      <p class="req-msg" id="req-msg" role="status" aria-live="polite"></p>
      <div class="req-actions">
        <button type="button" class="req-cancel" id="req-cancel">Cancel</button>
        <button type="submit" class="btn" id="req-send">Send request</button>
      </div>
    </form>
  </dialog>
  <script>{JS.replace("__CFG__", cfg)}</script>"""


JS = r"""(function(){var C=__CFG__,$=function(i){return document.getElementById(i)};
var d=$('req-dlg'),f=$('req-form'),t=$('req-text'),m=$('req-email'),n=$('req-n'),msg=$('req-msg'),send=$('req-send'),open=$('req-open'),t0=0;
if(!d||typeof d.showModal!=='function'){return;}
open.hidden=false;
function say(s,ok,bad){t.setAttribute('aria-invalid',bad===t);m.setAttribute('aria-invalid',bad===m);msg.textContent=s;msg.className='req-msg'+(ok?' ok':s?' err':'');}
open.addEventListener('click',function(){f.hidden=false;say('');send.disabled=false;send.textContent='Send request';t0=Date.now();d.showModal();t.focus();});
$('req-cancel').addEventListener('click',function(){d.close();});
d.addEventListener('click',function(e){if(e.target===d)d.close();});
t.addEventListener('input',function(){n.textContent=t.value.length;});
f.addEventListener('submit',function(e){e.preventDefault();
var r=t.value.trim(),em=m.value.trim();
if(!r){say('Tell us what you’d like added.',false,t);t.focus();return;}
if(r.length>C.max){say('Keep it under '+C.max+' characters.',false,t);t.focus();return;}
if(!m.checkValidity()||!/^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/.test(em)){say('Enter a valid email address.',false,m);m.focus();return;}
send.disabled=true;send.textContent='Sending…';say('');
fetch(C.endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({request:r,email:em,website:f.website.value,elapsed:Date.now()-t0,page:location.pathname})})
.then(function(res){return res.json().catch(function(){return {};}).then(function(j){return {ok:res.ok&&j.ok,j:j};});})
.then(function(x){if(x.ok){f.reset();n.textContent='0';say('Thanks, got it. We’ll email you when it’s added.',true);send.textContent='Sent';setTimeout(function(){if(d.open)d.close();},3500);}
else{say((x.j&&x.j.error)||'Couldn’t send that. Try again in a few minutes.');send.disabled=false;send.textContent='Send request';}})
.catch(function(){say('Couldn’t send that. Check your connection and try again.');send.disabled=false;send.textContent='Send request';});});
})();"""


def css(accent):
    """Styles for the box and dialog. `accent` is the site's CSS variable, e.g. var(--gold)."""
    return """
.req-box{margin:34px 0 10px;padding:20px 22px;background:var(--card);border:1px solid var(--line);border-radius:var(--radius);text-align:center}
.req-box h2{margin:0 0 6px;font-size:1.2rem}
.req-box .group-sub{margin:0 0 14px}
.req-box .btn{border:0;cursor:pointer;font:inherit;font-weight:700}
.req-dlg{width:min(520px,calc(100vw - 32px));padding:0;border:1px solid var(--line);border-radius:var(--radius);background:var(--card);color:var(--ink);box-shadow:var(--shadow)}
.req-dlg::backdrop{background:rgba(0,0,0,.65)}
.req-dlg form{display:flex;flex-direction:column;gap:6px;padding:20px 22px}
.req-dlg h2{margin:0 0 8px;font-size:1.15rem}
.req-dlg label{font-size:.9rem;color:var(--muted);margin-top:6px}
.req-dlg textarea,.req-dlg input[type=email]{width:100%;box-sizing:border-box;background:var(--card-2);color:var(--ink);border:1px solid var(--line);border-radius:9px;padding:10px 12px;font:inherit;font-size:.95rem}
.req-dlg textarea{resize:vertical;min-height:110px}
.req-dlg textarea:focus,.req-dlg input[type=email]:focus{outline:2px solid ACCENT;outline-offset:1px;border-color:transparent}
.req-count{align-self:flex-end;font-size:.78rem;color:var(--muted)}
.req-use{font-size:.8rem;color:var(--muted);margin:2px 0 0} .req-use a{text-decoration:underline}
.req-hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}
.req-msg{min-height:1.2em;margin:6px 0 0;font-size:.9rem}
.req-msg.ok{color:#5fc98f}.req-msg.err{color:#ff8a7a}
.req-actions{display:flex;justify-content:flex-end;gap:10px;margin-top:8px}
.req-actions .btn{border:0;cursor:pointer;font:inherit;font-weight:700}
.req-actions .btn:disabled{opacity:.6;cursor:default}
.req-cancel{background:transparent;color:var(--ink);border:1px solid var(--line);border-radius:9px;padding:9px 16px;font:inherit;cursor:pointer}
.req-cancel:hover{border-color:ACCENT}
""".replace("ACCENT", accent)
