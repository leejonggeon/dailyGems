"""로컬 확인용 서버: 브라우저 캐시를 쓰지 않도록 no-store 헤더를 붙인다."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class NoCache(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 8000), NoCache).serve_forever()
