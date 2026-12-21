import http.server, json, pathlib, sys, threading, os
sys.path.insert(0, "tests")
import test_cancel as t
class S(t.State):
    def do_GET(self):
        if self.path == "/dump":
            return self.answer(200, json.dumps({"locked": sorted(self.locks), "state": {k: {r["name"]: r["instances"][0].get("status", "ok") for r in v["resources"] if r["instances"]} for k, v in self.states.items()}}).encode())
        self.handle_any()
slow = float(sys.argv[1])
if slow: t.State.slow_write["/a"] = slow
root, temp = pathlib.Path("infra"), pathlib.Path(os.environ["RUNNER_TEMP"])
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 5555), S)
for name, code in {"a": t.SLOW % "sleep 900", "b": t.QUICK}.items():
    d = root / name; d.mkdir(parents=True)
    (d / "main.tf").write_text('terraform {\n  backend "http" {}\n}\n' + code)
    url = f"http://127.0.0.1:5555/{name}"
    (d / "backend.hcl").write_text("".join(f'{k} = "{v}"\n' for k, v in {"address": url, "lock_address": url, "unlock_address": url, "lock_method": "LOCK", "unlock_method": "UNLOCK"}.items()))
(temp / "stacks.txt").write_text("a\nb\n")
srv.serve_forever()
