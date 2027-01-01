"""Guided setup against a small stand-in for Jellyfin, which grants a normal account only what the real one does."""

import json
import re
import socket
import threading
import time
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from jellyneko import apitest, connect, window
from jellyneko.config import config_names
from jellyneko.credentials import DISCORD_APPLICATION_ID, CredentialStore
from jellyneko.jellyfin import JellyfinClient
from tests import test_options

ACCOUNTS = {"normal-token": "Mia", "admin-token": "Boss", "api-key": None}
LIBRARIES = [("Anime", "tvshows"), ("Movies", "movies"), ("Secret", "tvshows")]


class FakeJellyfin(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.quick_connect, self.approved, self.expired = True, False, False
        self.signed_out, self.paths = [], []
        self.url = f"http://127.0.0.1:{self.server_port}"
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.handle_call()

    do_POST = do_GET

    def handle_call(self):
        server, parts = self.server, urlsplit(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        token = (re.findall(r'Token="([^"]+)"', self.headers.get("Authorization", "")) or [""])[0]
        path = parts.path
        server.paths.append(path)
        if path == "/System/Info/Public":
            return self.reply({"Id": "abc", "ServerName": "Living room", "Version": "12.4.0"})
        if path == "/QuickConnect/Enabled":
            return self.reply(server.quick_connect)
        if path == "/QuickConnect/Initiate":
            return self.reply({"Secret": "s3cret", "Code": "123456"}, 200 if self.command == "POST" else 405)
        if path == "/QuickConnect/Connect":
            if server.expired or parse_qs(parts.query)["secret"] != ["s3cret"]:
                return self.reply({}, 404)
            return self.reply({"Authenticated": server.approved})
        if path == "/Users/AuthenticateWithQuickConnect" and server.approved and body == {"Secret": "s3cret"}:
            return self.reply({"User": {"Name": "Mia"}, "AccessToken": "normal-token"})
        if path == "/Users/AuthenticateByName":
            if body == {"Username": "Mia", "Pw": "right"}:
                return self.reply({"User": {"Name": "Mia"}, "AccessToken": "normal-token"})
            return self.reply({}, 401)
        if token not in ACCOUNTS:
            return self.reply({}, 401)
        admin = token != "normal-token"
        if path == "/Sessions/Logout":
            server.signed_out.append(token)
            return self.reply({})
        if path == "/Users/Me":
            return self.reply({"Name": ACCOUNTS[token]}) if ACCOUNTS[token] else self.reply({}, 400)
        if path == "/System/Info":
            return self.reply({"ServerName": "Living room", "Version": "12.4.0"}, 200 if admin else 403)
        if path == "/Users":
            return self.reply([{"Name": "Mia"}, {"Name": "Boss"}])
        if path == "/Library/VirtualFolders":   # administrators only
            return self.reply([{"Name": n, "CollectionType": k} for n, k in LIBRARIES], 200 if admin else 403)
        if path == "/UserViews":
            views = [*LIBRARIES[:2], ("Live TV", "livetv"), ("Playlists", "playlists")]
            return self.reply({"Items": [{"Name": n, "CollectionType": k} for n, k in views]})
        return self.reply({}, 404)


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.server = FakeJellyfin()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.host = self.server.url.removeprefix("http://")


class ConnectTest(ServerCase):
    def test_address_as_people_copy_it(self):
        for text in (self.host, self.server.url, f" {self.server.url}/ ", f"{self.server.url}/web/index.html#!/home.html",
                     f"{self.server.url}/web/#/home", f"{self.host}/web"):
            self.assertEqual(connect.check_server(text, at_home=True).url, self.server.url, text)
        self.assertEqual(connect.check_server(self.host, at_home=False).name, "Living room")

    def test_remote_servers_are_asked_with_https_first(self):
        tried = []

        def answer(url):
            tried.append(url)
            raise connect.ConnectError("no")

        with mock.patch.object(connect, "_server_at", answer), self.assertRaises(connect.ConnectError):
            connect.check_server("jellyfin.example.com", at_home=False)
        self.assertEqual(tried, ["https://jellyfin.example.com", "http://jellyfin.example.com",
                                 "http://jellyfin.example.com:8096"])

    def test_wrong_addresses_are_explained(self):
        for text in ("127.0.0.1:1", "ftp://example.com", "", "http://"):
            with self.assertRaises(connect.ConnectError, msg=text):
                connect.check_server(text, at_home=True)

    def test_warning_only_for_http_over_the_internet(self):
        for url in ("http://192.168.1.5:8096", "http://127.0.0.1", "http://server:8096", "http://nas.local", "http://100.100.1.2",
                    "https://example.com"):
            self.assertFalse(connect.is_unprotected(url), url)
        for url in ("http://example.com", "http://8.8.8.8:8096"):
            self.assertTrue(connect.is_unprotected(url), url)

    def test_search_finds_a_server_with_a_wrong_announced_address(self):
        """Docker servers often announce an address nobody can reach."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        self.addCleanup(sock.close)

        def answer():
            _, sender = sock.recvfrom(100)
            sock.sendto(b"no json", sender)
            sock.sendto(json.dumps({"Id": "abc", "Address": "http://127.0.0.1:1"}).encode(), sender)

        threading.Thread(target=answer, daemon=True).start()
        real = connect._server_at
        with mock.patch.object(connect, "_server_at", lambda url: real(url.replace(":8096", f":{self.server.server_port}"))):
            found = connect.find_servers(wait=0.4, port=sock.getsockname()[1], target="127.0.0.1")
        self.assertEqual([s.url for s in found], [self.server.url])

    def search(self, lost):
        """Search while the first `lost` questions get no answer."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))
        self.addCleanup(sock.close)
        asked = []

        def answer():
            try:
                while True:
                    _, sender = sock.recvfrom(100)
                    asked.append(sender)
                    if len(asked) > lost:
                        sock.sendto(json.dumps({"Id": "abc", "Address": self.server.url}).encode(), sender)
            except OSError:
                pass

        threading.Thread(target=answer, daemon=True).start()
        with mock.patch.object(connect, "REPEAT", 0.05), \
                mock.patch.object(connect.socket, "gethostname", side_effect=OSError):   # one adapter is enough here
            return connect.find_servers(wait=0.3, port=sock.getsockname()[1], target="127.0.0.1")

    def test_search_survives_lost_questions(self):
        self.assertEqual([s.url for s in self.search(lost=2)], [self.server.url], "asked again")
        self.assertEqual([s.url for s in self.search(lost=8)], [self.server.url], "second attempt")

    def test_sign_in(self):
        url = self.server.url
        secret, code = connect.quick_connect_start(url, "d")
        self.assertEqual(code, "123456")
        self.assertIsNone(connect.quick_connect_poll(url, "d", secret))
        self.server.approved = True
        self.assertEqual(connect.quick_connect_poll(url, "d", secret), connect.SignIn("Mia", "normal-token"))
        self.server.expired = True
        with self.assertRaises(connect.CodeExpired):
            connect.quick_connect_poll(url, "d", secret)
        self.server.quick_connect = False
        self.assertIsNone(connect.quick_connect_start(url, "d"))
        self.assertEqual(connect.password_sign_in(url, "d", "Mia", "right").user, "Mia")
        with self.assertRaises(connect.ConnectError) as caught:
            connect.password_sign_in(url, "d", "Mia", "wrong-password")
        self.assertNotIn("wrong-password", str(caught.exception))
        self.assertEqual(connect.api_key_users(url, "api-key"), ["Boss", "Mia"])
        with self.assertRaises(connect.ConnectError):
            connect.api_key_users(url, "nonsense")

    def test_libraries_and_connection_test_without_administrator_rights(self):
        url = self.server.url
        self.assertEqual([n for n, _ in JellyfinClient(url, "normal-token").libraries()], ["Anime", "Movies"])
        self.assertEqual([n for n, _ in JellyfinClient(url, "admin-token").libraries()], ["Anime", "Movies", "Secret"])
        for token, user in (("normal-token", "Mia"), ("admin-token", "Boss"), ("api-key", "Mia")):
            ok, text = apitest.test_jellyfin({"jellyfin.url": url, "jellyfin.api_key": token, "jellyfin.benutzer": user})
            self.assertTrue(ok, text)
        self.assertFalse(apitest.test_jellyfin({"jellyfin.url": url, "jellyfin.api_key": "x", "jellyfin.benutzer": "Mia"})[0])


class WizardTest(ServerCase, test_options.OptionsTest):
    """The whole setup in the real window; the tests of test_options are not repeated."""

    def setUp(self):
        test_options.OptionsTest.setUp(self)
        ServerCase.setUp(self)
        store = self.worker.config
        store.credentials = CredentialStore(self.path.with_name("credentials.dat"))
        store.credentials.save({"mal.client_id": "keep-me"})
        store.data["jellyfin"].update(url="", api_key="", benutzer="", bibliotheken=[])
        self.before = self.path.read_text(encoding="utf-8")
        for target in (mock.patch.object(window.prefs, "set"), mock.patch("jellyneko.setup_wizard.POLL", 20),
                       mock.patch("jellyneko.setup_wizard._open_url")):
            started = target.start()
            self.addCleanup(target.stop)
            self.prefs_set = getattr(self, "prefs_set", started)
        self.window.open_setup(welcome=True)
        self.wizard = self.window.wizard

    def text(self):
        def collect(widget):
            own = []
            try:
                own = [str(widget.cget("text"))]
            except Exception:
                pass
            return own + [t for child in widget.winfo_children() for t in collect(child)]
        return "\n".join(collect(self.wizard.body))

    def wait(self, text):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            self.root.update()
            if text in self.text():
                return
            time.sleep(0.01)
        self.fail(f"{text!r} did not appear:\n{self.text()}")

    def entries(self):
        return [w for w in self.wizard.body.winfo_children() if w.winfo_class() == "TEntry"]

    def enter_address(self):
        self.entries()[0].insert(0, self.host)
        self.wizard.buttons["Continue"].invoke()

    def choose(self, **kinds):
        for name, kind in kinds.items():
            on, art, _ = self.wizard.library_vars[name]
            on.set(True)
            art.set(kind)
        self.wizard.buttons["Save and finish"].invoke()

    def test_normal_account_on_a_remote_server(self):
        self.wizard.buttons["Start setup"].invoke()
        self.wizard.show_remote()
        self.enter_address()
        self.wait("123456")
        self.assertNotIn("Use an API key", self.wizard.buttons)
        self.server.approved = True
        self.wait("Signed in as Mia. Only")
        self.assertNotIn("Secret", self.text(), "libraries the account has no access to")
        self.wizard.buttons["Save and finish"].invoke()
        self.wait("Select at least one library.")
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before, "nothing is saved before the end")
        self.choose(Anime="Anime", Movies="TV show")
        self.wait("All set!")
        saved = self.worker.config.credentials.load()
        self.assertEqual(saved, {"jellyfin.url": self.server.url, "jellyfin.api_key": "normal-token",
                                 "jellyfin.benutzer": "Mia", "mal.client_id": "keep-me"})
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("normal-token", raw)
        data = config_names.to_internal(tomllib.loads(raw))
        self.assertEqual(data["jellyfin"]["bibliotheken"], ["Anime", "Movies"])
        self.assertEqual(data["arten"]["Movies"], "serie")
        self.assertEqual(self.window.cred_vars["jellyfin.benutzer"].get(), "Mia")
        self.assertEqual(self.worker.config.missing(), [])
        self.wizard.buttons["Finish"].invoke()
        self.assertEqual(self.server.signed_out, [], "the sign-in is in use")
        self.assertFalse(self.wizard.winfo_exists())

    def test_password_when_quick_connect_is_off(self):
        self.server.quick_connect = False
        self.wizard.show_remote()
        self.enter_address()
        self.wait("Quick Connect is turned off")
        name, password = self.entries()
        name.insert(0, "Mia")
        password.insert(0, "wrong")
        self.wizard.buttons["Sign in"].invoke()
        self.wait("Name or password is wrong")
        password.delete(0, "end")
        password.insert(0, "right")
        self.wizard.buttons["Sign in"].invoke()
        self.wait("Signed in as Mia. Only")
        self.choose(Movies="Movie")
        self.wait("All set!")
        self.assertNotIn("right", self.worker.config.credentials.load().values())

    def test_api_key_at_home(self):
        with mock.patch.object(connect, "find_servers", lambda: [connect.Server("Living room", self.server.url)]):
            self.wizard.show_search()
            self.wait("Is this your Jellyfin server?")
        self.wizard._use(connect.Server("Living room", self.server.url))
        self.wait("123456")
        self.wizard.buttons["Use an API key"].invoke()
        self.entries()[0].insert(0, "api-key")
        self.wizard.buttons["Continue"].invoke()
        self.wait("Which account do you watch with?")
        account = [w for f in self.wizard.body.winfo_children() for w in f.winfo_children() if w.winfo_class() == "TCombobox"][0]
        self.assertEqual(account.cget("values"), ("Boss", "Mia"))
        account.set("Mia")
        self.wizard.buttons["Continue"].invoke()
        self.wait("Signed in as Mia. Only")
        self.wizard.close()
        time.sleep(0.1)
        self.assertEqual(self.server.signed_out, [], "an API key is never ended")

    def test_no_server_found_asks_for_the_address(self):
        with mock.patch.object(connect, "find_servers", lambda: []):
            self.wizard.show_search()
            self.wait("No server found")
        self.assertEqual(len(self.entries()), 1)

    def test_closing_changes_nothing_and_ends_the_unused_sign_in(self):
        self.server.approved = True
        self.wizard.show_remote()
        self.enter_address()
        self.wait("Signed in as Mia. Only")
        self.wizard.close()
        end = time.monotonic() + 3
        while not self.server.signed_out and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual(self.server.signed_out, ["normal-token"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.before)
        self.assertEqual(self.worker.config.credentials.load(), {"mal.client_id": "keep-me"})

    def test_expired_code(self):
        self.server.expired = True
        self.wizard.show_remote()
        self.enter_address()
        self.wait("This code has expired. Choose New code.")

    def test_doing_it_without_help_is_remembered(self):
        self.wizard.buttons["I'll do it myself"].invoke()
        self.prefs_set.assert_called_with("setup_skipped", True)
        self.assertEqual((self.window.page, self.window.section), ("einstellungen", "credentials"))

    def test_discord_is_built_in_but_can_be_replaced(self):
        store = self.worker.config
        store.data["discord"]["application_id"] = ""
        store.credentials.apply(store.data)
        self.assertEqual(store.data["discord"]["application_id"], DISCORD_APPLICATION_ID)
        self.assertEqual(self.window.cred_vars["discord.application_id"].get(), "")
        store.credentials.save({"discord.application_id": "42"})
        store.credentials.apply(store.data)
        self.assertEqual(store.data["discord"]["application_id"], "42")


for _name in [n for n in vars(test_options.OptionsTest) if n.startswith("test_")]:
    setattr(WizardTest, _name, None)

if __name__ == "__main__":
    unittest.main()
