import zipfile, hashlib, base64, os, sys
# minimal wheel: package retopro_core with an executable and a ctypes dylib
out=sys.argv[1]; files={"retopro_core/__init__.py":(b"import os\nHERE=os.path.dirname(__file__)\n",0o644)}
for f in ("retopro_engine","libretopro.dylib"): files["retopro_core/"+f]=(open(sys.argv[2]+"/"+f,"rb").read(),0o755)
di="retopro_core-0.1.0.dist-info/"
files[di+"METADATA"]=(b"Metadata-Version: 2.1\nName: retopro_core\nVersion: 0.1.0\n",0o644)
files[di+"WHEEL"]=(b"Wheel-Version: 1.0\nGenerator: mk\nRoot-Is-Purelib: false\nTag: py3-none-macosx_13_0_arm64\n",0o644)
rec="".join(f"{n},sha256={base64.urlsafe_b64encode(hashlib.sha256(d).digest()).rstrip(b'=').decode()},{len(d)}\n" for n,(d,_) in files.items())+di+"RECORD,,\n"
files[di+"RECORD"]=(rec.encode(),0o644)
with zipfile.ZipFile(out,"w",zipfile.ZIP_DEFLATED) as z:
    for n,(d,m) in files.items():
        i=zipfile.ZipInfo(n,(2026,1,1,0,0,0)); i.external_attr=(0o100000|m)<<16; z.writestr(i,d)
