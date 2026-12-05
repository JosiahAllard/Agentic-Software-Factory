"""A stand-in ComfyUI HTTP endpoint on 127.0.0.1, enough for comfy_gen.py check and upscale:
/system_stats, /models, /upload/image, /prompt, /history/<id> and /view. `models` is the model
file list it reports; `requests` records every (method, path) it answered."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROMPT_ID = 'fake-1'
IMAGE = b'\x89PNG fake'


class FakeComfy:
    def __init__(self, models=()):
        self.models = list(models)
        self.requests = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body, ctype='application/json'):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(200)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.requests.append(('GET', self.path))
                path = self.path.split('?', 1)[0]
                if path == '/system_stats':
                    return self._send({'system': {'comfyui_version': 'fake'},
                                       'devices': [{'name': 'fake GPU', 'vram_free': 0}]})
                if path == '/models':
                    return self._send(['upscale_models'])
                if path.startswith('/models/'):
                    return self._send(fake.models)
                if path == '/history/' + PROMPT_ID:
                    return self._send({PROMPT_ID: {
                        'status': {'completed': True, 'status_str': 'success'},
                        'outputs': {'4': {'images': [{'filename': 'up.png', 'subfolder': '',
                                                      'type': 'output'}]}}}})
                if path == '/view':
                    return self._send(IMAGE, 'image/png')
                self.send_error(404)

            def do_POST(self):
                fake.requests.append(('POST', self.path))
                self.rfile.read(int(self.headers.get('Content-Length') or 0))
                if self.path == '/upload/image':
                    return self._send({'name': 'in.png', 'subfolder': 'agent'})
                if self.path == '/prompt':
                    return self._send({'prompt_id': PROMPT_ID})
                self.send_error(404)

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
