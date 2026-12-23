"""makes a local wifi qr code page for the phone demo"""

from pathlib import Path
import secrets
import re
import qrcode
import qrcode.image.svg

root = Path(__file__).resolve().parents[2]
key = root / "firmware/desk_s3/phone_key.local.h"
if not key.exists():
    password = secrets.token_hex(10)
    with key.open("x", encoding="ascii") as f:
        f.write(f'static constexpr char kPhonePassword[] = "{password}";\n')
password = re.search(r'"([a-f0-9]{20})"', key.read_text()).group(1)
out = root / "build/owner"
out.mkdir(exist_ok=True, parents=True)


def qr(data):
    return (
        qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage)
        .to_string()
        .decode()
    )


card = f"""<!DOCTYPE html><meta charset=utf-8><title>Lockbox · Private setup</title>
<style>body{{font:17px system-ui;background:#212121;color:#d6dae0;text-align:center;margin-top:6vh}}
section{{display:inline-block;vertical-align:top;margin:20px}}svg{{width:260px;height:260px;background:white}}code{{font-size:17px}}</style>
<h2>Lockbox · Private setup</h2><p>Keep this screen private. Anyone with this password can disarm the demo.</p>
<section><h3>1 · Join Lockbox-Desk</h3>{qr('WIFI:T:WPA;S:Lockbox-Desk;P:'+password+';;')}<p><code>{password}</code></p>Stay connected without internet.</section>
<section><h3>2 · Open the status page</h3>{qr('http://192.168.4.1/')}<p>http://192.168.4.1/</p>Disconnect Wi-Fi to rearm.</section>"""
(out / "pair.html").write_text(card, encoding="utf8")
