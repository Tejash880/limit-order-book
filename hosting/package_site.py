"""Build a minimal Vercel file manifest without local account data."""
import base64
import hashlib
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1]
html = (root / "sim/orderbook_ui.html").read_text("utf8")
html = html.replace('id="forgot-link"', 'id="forgot-link"').replace(
    "field('forgot-link').onclick = () => {",
    """field('forgot-link').onclick = () => {
      if (!window.emailRecovery) {
        field('reset-note').textContent = 'Enter the private backup code you saved when you created your account or last reset your password.';
        field('new-code').hidden = true;
        showAuthTab('reset');
        return;
      }""")
html = html.replace('<label for="reg-phone">','<label hidden for="reg-phone" style="display:none">').replace('id="reg-phone"', 'id="reg-phone" style="display:none"')
script = html.split("<script>",1)[1].split("</script>",1)[0]
sha = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
headers = {
    "Content-Security-Policy":f"default-src 'none'; script-src 'sha256-{sha}'; style-src 'unsafe-inline'; img-src data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'",
    "X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY","Referrer-Policy":"no-referrer","Cache-Control":"no-store",
}
config = {
    "rewrites":[{"source":"/api/:method","destination":"/api/index?method=:method"},
                {"source":"/health","destination":"/api/index?method=health"},
                {"source":"/ready","destination":"/api/index?method=ready"},
                {"source":"/sim/orderbook_ui.html","destination":"/index.html"}],
    "headers":[{"source":"/(.*)","headers":[{"key":k,"value":v} for k,v in headers.items()]}],
    "functions":{"api/index.py":{"includeFiles":"sim/**"}},
    "regions":["bom1"],
}
files = {
    "vercel.json":json.dumps(config),
    "requirements.txt":"argon2-cffi==25.1.0\n",
    "api/index.py":(root/"hosting/index.py").read_text("utf8"),
    "sim/__init__.py":"\n",
    "sim/demo_server.py":(root/"sim/demo_server.py").read_text("utf8"),
    "sim/orderbook_ui.html":html,
    "public/index.html":html,
}
print(json.dumps([{"file":name,"data":base64.b64encode(value.encode()).decode(),"encoding":"base64"} for name,value in files.items()]))
