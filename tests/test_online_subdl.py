import contextlib
import io
import json
import os
import sys
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import online  # noqa: E402

KEY = "sekret-test-voti-123"
RESPONSE = {"status": True, "results": [], "subtitles": [
    {"release_name": "Film.2010.1080p", "name": "SUBDL::x", "url": "/subtitle/3197651-3213944.zip",
     "full_season": False, "fps": "23.976"},
    {"release_name": "Sezoon", "url": "/subtitle/1-2.zip", "full_season": True},
]}


def run_search(fake_get, key=KEY, lang="eng", **kw):
    env = {"SUBDL_API_KEY": key} if key else {}
    buf = io.StringIO()
    with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(online, "_get", fake_get), \
            mock.patch.object(online, "_subdl_warned", False), contextlib.redirect_stdout(buf):
        out = online.search_subdl("Film", "2010", lang, **kw)
    return out, buf.getvalue()


def make_zip(n=60):
    text = "".join(f"{i}\n00:00:{i % 60:02d},000 --> 00:00:{i % 60:02d},500\nrida {i}\n\n"
                   for i in range(1, n + 1))
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w") as zf:
        zf.writestr("a.srt", text)
    return bio.getvalue()


class SubdlSearchTest(unittest.TestCase):
    def test_parses_json_into_dicts(self):
        urls = []

        def fake(url):
            urls.append(url)
            return json.dumps(RESPONSE).encode()

        out, _ = run_search(fake)
        self.assertEqual(out, [{"id": "3197651-3213944", "url": "https://dl.subdl.com/subtitle/3197651-3213944.zip",
                                "release": "Film.2010.1080p", "rating": 0.0, "source": "subdl"}])
        self.assertIn("languages=EN", urls[0])
        self.assertIn("type=movie", urls[0])
        self.assertIn("year=2010", urls[0])

    def test_estonian_language_code(self):
        urls = []
        run_search(lambda u: urls.append(u) or json.dumps(RESPONSE).encode(), lang="est")
        self.assertIn("languages=ET", urls[0])

    def test_missing_key_returns_empty_without_network(self):
        fake = mock.Mock(side_effect=AssertionError("võrgukutse"))
        out, printed = run_search(fake, key=None)
        self.assertEqual(out, [])
        fake.assert_not_called()
        self.assertIn("SUBDL_API_KEY", printed)

    def test_missing_key_warns_only_once(self):
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(online, "_subdl_warned", False), \
                contextlib.redirect_stdout(buf):
            online.search_subdl("Film", None, "eng")
            online.search_subdl("Film", None, "est")
        self.assertEqual(buf.getvalue().count("SUBDL_API_KEY"), 1)

    def test_status_false_returns_empty_and_hides_key(self):
        body = json.dumps({"status": False, "error": f"bad key {KEY}"}).encode()
        out, printed = run_search(lambda u: body)
        self.assertEqual(out, [])
        self.assertIn("SubDL otsing ebaõnnestus", printed)
        self.assertNotIn(KEY, printed)

    def test_http_error_returns_empty_and_hides_key(self):
        def fake(url):
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)

        out, printed = run_search(fake)
        self.assertEqual(out, [])
        self.assertIn("HTTP 403", printed)
        self.assertNotIn(KEY, printed)

    def test_network_and_json_errors_hide_key(self):
        def boom(url):
            raise OSError(f"fail {url}")

        for fake in (boom, lambda u: b"not json"):
            out, printed = run_search(fake)
            self.assertEqual(out, [])
            self.assertNotIn(KEY, printed)

    def test_file_name_fallback_when_title_finds_nothing(self):
        urls = []

        def fake(url):
            urls.append(url)
            return json.dumps({"status": True, "subtitles": []} if len(urls) == 1 else RESPONSE).encode()

        out, _ = run_search(fake, video=Path("D:/x/Film.2010.mkv"))
        self.assertEqual(len(urls), 2)
        self.assertIn("file_name=Film.2010.mkv", urls[1])
        self.assertEqual(len(out), 1)


    def test_error_printed_once_when_both_queries_fail(self):
        def fake(url):
            raise urllib.error.HTTPError(url, 500, "err", {}, None)

        out, printed = run_search(fake, video=Path("D:/x/Film.2010.mkv"))
        self.assertEqual(out, [])
        self.assertEqual(printed.count("SubDL otsing ebaõnnestus"), 1)

    def test_no_error_when_fallback_succeeds(self):
        calls = []

        def fake(url):
            calls.append(url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(url, 500, "err", {}, None)
            return json.dumps(RESPONSE).encode()

        out, printed = run_search(fake, video=Path("D:/x/Film.2010.mkv"))
        self.assertEqual(len(out), 1)
        self.assertNotIn("ebaõnnestus", printed)

    def test_cant_find_movie_is_zero_results_not_error(self):
        body = json.dumps({"status": False, "error": "can't find movie or tv"}).encode()
        out, printed = run_search(lambda u: body, video=Path("D:/x/Film.2010.mkv"))
        self.assertEqual(out, [])
        self.assertNotIn("ebaõnnestus", printed)


class ParseTitleTest(unittest.TestCase):
    def check(self, path, title, year):
        self.assertEqual(online.parse_title(Path(path)), (title, year))

    def test_prefixed_scene_name(self):
        self.check("D:/Video/[LetsPostIt.com-2024] - Selina Bentz - Sex on the Side.mp4",
                   "Sex on the Side", "2024")

    def test_dotted_release_name(self):
        self.check("D:/Video/Movie.Name.2019.1080p.mkv", "Movie Name", "2019")

    def test_plex_folder_name(self):
        self.check("D:/Video/Movie Name (2019)/file.mkv", "Movie Name", "2019")

    def test_no_year(self):
        self.check("D:/Video/Plain Name.mkv", "Plain Name", None)

    def test_folder_without_year_is_ignored(self):
        self.check("D:/Video/PART 1, Upto Oct/Real Title 2020.mkv", "Real Title", "2020")

    def test_pipeline_movie_title_uses_same_helper(self):
        import pipeline
        self.assertEqual(pipeline.movie_title(Path("D:/V/[X.com-2024] - A B - Sex on the Side.mp4")),
                         "Sex on the Side")


class SubdlDownloadTest(unittest.TestCase):
    def test_download_url_has_no_api_key(self):
        urls = []
        item = {"id": "1-2", "url": "https://dl.subdl.com/subtitle/1-2.zip", "release": "r", "source": "subdl"}
        with mock.patch.object(online, "_get", lambda u: urls.append(u) or make_zip()):
            cand = online.download(item, "eng", 24.0)
        self.assertIsNotNone(cand)
        self.assertEqual(urls, ["https://dl.subdl.com/subtitle/1-2.zip"])
        self.assertNotIn("api_key", urls[0])

    def test_search_result_download_url_is_dl_host_plus_path(self):
        out, _ = run_search(lambda u: json.dumps(RESPONSE).encode())
        self.assertEqual(out[0]["url"], "https://dl.subdl.com/subtitle/3197651-3213944.zip")
        self.assertNotIn("api_key", out[0]["url"])


class MixTest(unittest.TestCase):
    def test_mix_alternates_sources(self):
        os_items = [{"id": f"o{i}", "rating": 10 - i, "source": "opensubtitles"} for i in range(8)]
        sd_items = [{"id": f"s{i}", "rating": 0, "source": "subdl"} for i in range(8)]
        ids = [x["id"] for x in online._mix(os_items + sd_items)]
        self.assertEqual(ids, ["o0", "s0", "o1", "s1", "o2", "s2"])

    def test_mix_fills_from_other_source_when_one_is_short(self):
        items = [{"id": "s0", "rating": 0, "source": "subdl"}] + \
                [{"id": f"o{i}", "rating": 1, "source": "opensubtitles"} for i in range(8)]
        ids = [x["id"] for x in online._mix(items)]
        self.assertEqual(len(ids), online.MAX_CANDIDATES)
        self.assertIn("s0", ids)

    def test_find_synced_mixes_both_sources(self):
        video = Path("C:/x/Film (2010)/Film.mkv")
        os_items = [{"id": f"o{i}", "url": "u", "release": "r", "rating": 9, "source": "opensubtitles"}
                    for i in range(8)]
        sd_items = [{"id": f"s{i}", "url": "u", "release": "r", "rating": 0.0, "source": "subdl"}
                    for i in range(8)]
        asked = []

        def fake_download(item, lang, fps):
            asked.append(item["id"])
            return None

        ref = (online.np.array([1.0, 2.0, 3.0]), "subtiitrirada #2 (subrip)")
        with mock.patch.object(online, "search", return_value=os_items), \
                mock.patch.object(online, "search_subdl", return_value=sd_items), \
                mock.patch.object(online, "download", fake_download), \
                mock.patch.object(online, "_video_fps", return_value=24.0), \
                mock.patch.object(online.time, "sleep"), \
                mock.patch.object(online, "reference_times", return_value=ref), \
                contextlib.redirect_stdout(io.StringIO()):
            online.find_synced(video, "eng", {})
        self.assertEqual(len(asked), online.MAX_CANDIDATES)
        self.assertTrue(any(i.startswith("s") for i in asked))
        self.assertTrue(any(i.startswith("o") for i in asked))


if __name__ == "__main__":
    unittest.main()
