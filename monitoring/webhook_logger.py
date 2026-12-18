import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        data = json.loads(body or b"{}")
        for a in data.get("alerts", []):
            print(f"[{a['status'].upper()}] {a['labels'].get('alertname')} - {a['annotations'].get('summary')}", flush=True)
        self.send_response(200)
        self.end_headers()
    
    def log_message(self, *args):
        pass

HTTPServer(("0.0.0.0", 9000), Handler).serve_forever()