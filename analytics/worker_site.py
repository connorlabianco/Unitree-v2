"""Stage an integrated static UniTree site; no cloud writes in this module.

Only for an owner-verified asset-only Worker. Compare deployed planner assets
before any version upload to avoid replacing an unrelated/modified site.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import uuid
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from analytics.refresh import HERE, ROOT, require, write_json

NAV = '      <a href="analytics/">Analytics</a>\n'
NAV_MARKER = '    </nav>'
SAFE_SUFFIXES = {".html", ".css", ".js", ".json"}
PROBE_FILES = ("index.html","app.js","degree.js","engine.js","style.css","worker.js",
               "data/manifest.json","data/schedule.json","data/planner.json","data/degrees.json")


def integrated_index(source):
    text=source.read_text(encoding="utf-8")
    require(text.count(NAV_MARKER)==1,"Unexpected main navigation: inspect the existing site")
    require(NAV not in text,"Duplicate analytics navigation")
    return text.replace(NAV_MARKER,NAV+NAV_MARKER)


def stage_site(source, public, output):
    source=source.resolve()
    public=public.resolve()
    output=output.resolve()
    require(output.name=="worker_site" and source not in output.parents and output not in source.parents,
            "Use a separate worker_site staging directory")
    require({p.name for p in public.iterdir()}=={"index.html","data.json"},"Dashboard output has unexpected files")
    require(not (source/"analytics").exists(),"Existing site has an analytics folder; inspect instead of overwriting")
    for file in source.rglob("*"):
        require(not file.is_symlink(),"Refusing symlink in public site")
        if file.is_file():
            require(file.name==".nojekyll" or file.suffix in SAFE_SUFFIXES,"Unexpected site file")
            require(not any(part.startswith(".") for part in file.relative_to(source).parts) or file.name==".nojekyll",
                    "Refusing hidden site files")
    if output.exists():
        require((output/".unitree-staged").is_file(),"Refusing to replace an unrelated output folder")
        shutil.rmtree(output)
    shutil.copytree(source,output,ignore=shutil.ignore_patterns(".nojekyll"))
    (output/"index.html").write_text(integrated_index(source/"index.html"),encoding="utf-8")
    target=output/"analytics"
    target.mkdir()
    for name in ("index.html","data.json"):
        require(not (public/name).is_symlink(),"Refusing dashboard symlink")
        shutil.copy2(public/name,target/name)
    # Staging marker resides OUTSIDE any deployable output when preparing config.
    (output/".unitree-staged").write_text("Generated static asset bundle\n")
    return output


def normalized(data):
    return data.replace(b"\r\n",b"\n")


# Cloudflare Web Analytics adds one external beacon immediately before </body>.
# Do not ignore arbitrary HTML or any differences in other website assets.
CF_ANALYTICS_BEACON = re.compile(
    rb'<script type="module" src="https://static\.cloudflareinsights\.com/beacon\.min\.js/v[a-f0-9]+" '
    rb'integrity="sha512-[A-Za-z0-9+/]{86}==" '
    rb"data-cf-beacon='\{\"version\":\"[0-9.]+\",\"token\":\"[a-f0-9]{32}\",\"r\":[0-9]+,\"spa\":[0-9]+\}' "
    rb'crossorigin="anonymous"></script>\n(?=</body>\n</html>\n?\Z)'
)


def verify_live(url, source, bundle, *, fetch=None):
    parsed=urlparse(url)
    require(parsed.scheme=="https" and parsed.hostname and not parsed.username and not parsed.password
            and parsed.path in ("","/") and not parsed.query and not parsed.fragment,
            "Use the existing HTTPS UniTree site origin only")
    origin=url.rstrip("/")
    if fetch is None:
        def fetch(path):
            req=Request(origin+"/"+path,headers={"User-Agent":"UniTreeDeploymentPreflight/1.0",
                        "Accept-Encoding":"identity","Cache-Control":"no-cache"})
            with urlopen(req,timeout=20) as response:
                resolved=urlparse(response.geturl())
                require(resolved.netloc==parsed.netloc and resolved.scheme=="https","Live site redirected to a different origin")
                data=response.read(12*1024*1024+1)
            require(len(data)<=12*1024*1024,"Live asset exceeded preflight limit")
            return data
    for name in PROBE_FILES:
        path="" if name=="index.html" else name
        actual=normalized(fetch(path))
        expected={normalized((source/name).read_bytes()),normalized((bundle/name).read_bytes())}
        if name == "index.html" and actual not in expected:
            actual = CF_ANALYTICS_BEACON.sub(b"", actual, count=1)
        require(actual in expected,f"Existing Worker differs from checked-in planner: {name}. Stop and reconcile deployed version.")
    return len(PROBE_FILES)


def validate_name(name):
    require(bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}",name or "")),"Enter the exact existing Worker name")
    return name


def make_config(name,bundle):
    validate_name(name)
    require(bundle.name=="worker_site" and (bundle/".unitree-staged").is_file(),"Missing verified staged bundle")
    # .assetsignore is consumed by Wrangler and excludes the ownership marker.
    (bundle/".assetsignore").write_text(".unitree-staged\n.assetsignore\n",encoding="utf-8")
    config=bundle.parent/"wrangler.worker.json"
    write_json(config,{"name":name,"compatibility_date":"2026-12-30",
                       "assets":{"directory":"./worker_site","html_handling":"auto-trailing-slash"},
                       "keep_vars":True,"send_metrics":False})
    return config


def version_id(value):
    try:
        parsed=uuid.UUID(value)
    except (ValueError,AttributeError,TypeError):
        raise ValueError("Enter an exact Worker version UUID") from None
    require(str(parsed)==value.lower(),"Invalid Worker version UUID")
    return str(parsed)


def uploaded_version(path,name):
    records=[json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    versions=[r for r in records if r.get("type")=="version-upload"]
    require(len(versions)==1 and versions[0]["worker_name"]==validate_name(name),"Unexpected Wrangler upload record")
    return version_id(versions[0]["version_id"])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,default=HERE/"output/cloud")
    p.add_argument("--worker-name")
    p.add_argument("--verify-live")
    p.add_argument("--version-file",type=Path)
    p.add_argument("--approved-version")
    a=p.parse_args()
    if a.version_file:
        print(uploaded_version(a.version_file,a.worker_name))
        return
    if a.approved_version:
        print(version_id(a.approved_version))
        return
    bundle=stage_site(ROOT/"site",a.output/"public",a.output/"worker_site")
    if a.worker_name:
        require(bool(a.verify_live),"Live origin required before preparing deploy configuration")
        print("Verified live planner asset probes:",verify_live(a.verify_live,ROOT/"site",bundle))
        print("Worker config:",make_config(a.worker_name,bundle))
    else:
        print(bundle)


if __name__=="__main__":
    main()
