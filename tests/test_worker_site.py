from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from analytics.refresh import ROOT
from analytics.worker_site import (NAV, PROBE_FILES, make_config, stage_site,
                                   uploaded_version, verify_live)


class WorkerSiteTests(unittest.TestCase):
    def test_same_origin_bundle_and_preflight(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            public=root/"public"
            public.mkdir()
            (public/"index.html").write_text("<html>Analytics</html>")
            (public/"data.json").write_text("{}")
            source=ROOT/"site"
            before=(source/"index.html").read_bytes()
            bundle=stage_site(source,public,root/"worker_site")
            self.assertEqual((source/"index.html").read_bytes(),before)
            self.assertIn(NAV,(bundle/"index.html").read_text())
            self.assertEqual((bundle/"analytics/data.json").read_text(),"{}")
            self.assertEqual((bundle/"app.js").read_bytes(),(source/"app.js").read_bytes())
            def original(path):
                return (source/(path or "index.html")).read_bytes()
            self.assertEqual(verify_live("https://unitree.example.com",source,bundle,fetch=original),len(PROBE_FILES))
            def integrated(path):
                return (bundle/(path or "index.html")).read_bytes()
            self.assertEqual(verify_live("https://unitree.example.com",source,bundle,fetch=integrated),len(PROBE_FILES))
            with self.assertRaisesRegex(ValueError,"Existing Worker differs"):
                verify_live("https://unitree.example.com",source,bundle,fetch=lambda _:b"unrelated site")
            beacon = (
                b'<script type="module" src="https://static.cloudflareinsights.com/beacon.min.js/v123abc" '
                b'integrity="sha512-' + b'A' * 86 + b'==" '
                b"data-cf-beacon='\"PLACEHOLDER\"' "
                b'crossorigin="anonymous"></script>\n'
            ).replace(b'"PLACEHOLDER"', b'{"version":"2024.11.0","token":"'+b'0'*32+b'","r":1,"spa":2}')
            def with_beacon(path):
                body = original(path)
                return body.replace(b"</body>", beacon+b"</body>") if not path else body
            self.assertEqual(verify_live("https://unitree.example.com",source,bundle,fetch=with_beacon),len(PROBE_FILES))
            def with_other_change(path):
                return with_beacon(path).replace(b"Course explorer", b"Changed course explorer")
            with self.assertRaisesRegex(ValueError,"Existing Worker differs"):
                verify_live("https://unitree.example.com",source,bundle,fetch=with_other_change)
            def wrong_host(path):
                return with_beacon(path).replace(b"static.cloudflareinsights.com",b"example.org")
            with self.assertRaisesRegex(ValueError,"Existing Worker differs"):
                verify_live("https://unitree.example.com",source,bundle,fetch=wrong_host)
            def changed_script(path):
                return with_beacon(path) + (b"// changed" if path=="app.js" else b"")
            with self.assertRaisesRegex(ValueError,"Existing Worker differs.*app.js"):
                verify_live("https://unitree.example.com",source,bundle,fetch=changed_script)
            config=json.loads(make_config("unitree",bundle).read_text())
            self.assertNotIn("routes",config)
            self.assertNotIn("main",config)
            self.assertTrue(config["keep_vars"])
            self.assertEqual(config["assets"]["directory"],"./worker_site")
            self.assertIn(".unitree-staged",(bundle/".assetsignore").read_text())
            # Staging can be repeated without affecting source.
            stage_site(source,public,bundle)

    def test_version_output_parsing(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"wrangler.jsonl"
            version="12345678-1234-1234-1234-123456789abc"
            path.write_text(json.dumps({"type":"wrangler-session"})+"\n"+json.dumps({
                "type":"version-upload","worker_name":"unitree","version_id":version})+"\n")
            self.assertEqual(uploaded_version(path,"unitree"),version)
            with self.assertRaisesRegex(ValueError,"Unexpected Wrangler"):
                uploaded_version(path,"not-unitree")


if __name__=="__main__":
    unittest.main()
