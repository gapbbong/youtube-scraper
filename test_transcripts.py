import json
from unittest import mock
from fastapi import HTTPException
import app as A

def post(videos):
    return A.get_transcripts(A.TranscriptRequest(videos=videos))

J3 = json.dumps({"events": [{"segs": [{"utf8": "안녕"}, {"utf8": " 하세요"}]}, {"segs": [{"utf8": "\n"}]},
                            {"segs": [{"utf8": "안녕 하세요"}]}, {"segs": [{"utf8": "a &amp; b"}]}]})
VTT = "WEBVTT\nKind: captions\n\nNOTE x\nhidden\n\n1\n00:00:01.000 --> 00:00:02.000\n<c>Hello</c> <00:00:01.500>world\n\n00:00:02.000 --> 00:00:03.000\nHello world\n"
OK = "https://www.youtube.com/api/timedtext?v=abcdefghijk"


def test_ids():
    assert A.extract_video_id("dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert A.extract_video_id("https://youtu.be/dQw4w9WgXcQ?t=1") == "dQw4w9WgXcQ"
    assert A.extract_video_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&x=1") == "dQw4w9WgXcQ"
    for bad in ["http://127.0.0.1/watch?v=dQw4w9WgXcQ", "https://evil.com/watch?v=dQw4w9WgXcQ",
                "https://youtube.com.evil.com/watch?v=dQw4w9WgXcQ", "file:///etc/passwd", "short"]:
        assert A.extract_video_id(bad) is None


def test_parsers():
    assert A.parse_json3(J3) == "안녕 하세요\na & b"
    assert A.parse_vtt(VTT) == "Hello world"


def test_pick_priority():
    info = {"subtitles": {"en": [{"ext": "vtt", "url": "m"}]},
            "automatic_captions": {"ko": [{"ext": "json3", "url": "a"}]}}
    assert A._pick_track(info, ["ko", "en"])[2:] == ("ko", "auto")
    info["subtitles"]["ko"] = [{"ext": "vtt", "url": "k"}, {"ext": "json3", "url": "kj"}]
    assert A._pick_track(info, ["ko", "en"]) == ("kj", "json3", "ko", "manual")
    assert A._pick_track({"automatic_captions": {"fr": []}}, ["ko", "en"]) is None


def test_ssrf_download():
    for u in ["http://www.youtube.com/x", "https://169.254.169.254/", "https://evil.com/?youtube.com", "https://notyoutube.com/"]:
        assert not A._is_safe_subtitle_url(u)
    assert A._is_safe_subtitle_url(OK)


def test_endpoint():
    infos = {"aaaaaaaaaaa": {"title": "T", "subtitles": {"ko": [{"ext": "json3", "url": OK}]}},
             "bbbbbbbbbbb": {"title": "N"},
             "ccccccccccc": {"title": "E", "automatic_captions": {"en": [{"ext": "vtt", "url": OK}]}}}

    def fi(v):
        if v == "ddddddddddd":
            raise RuntimeError("boom")
        return infos[v]

    dl = lambda u: VTT if u.endswith("abcdefghijk") and False else J3
    infos["ccccccccccc"]["automatic_captions"]["en"][0]["ext"] = "json3"
    with mock.patch.object(A, "_fetch_info", fi), mock.patch.object(A, "_download_subtitle", dl):
        r = post(["aaaaaaaaaaa", "https://youtu.be/bbbbbbbbbbb", "ddddddddddd",
                  "http://localhost/x", "aaaaaaaaaaa", "ccccccccccc"])
    res = r["results"]
    assert (r["total"], r["succeeded"], r["failed"]) == (6, 2, 4)
    assert res[0]["success"] and res[0]["language"] == "ko" and res[0]["source"] == "manual"
    assert "No Korean" in res[1]["error"] and "boom" in res[2]["error"]
    assert "Invalid" in res[3]["error"] and res[4]["error"] == "Duplicate video"
    assert res[5]["language"] == "en" and res[5]["source"] == "auto"


def test_limits():
    for vids in ([], ["aaaaaaaaaaa"] * 21):
        try:
            post(vids)
            assert False
        except HTTPException as e:
            assert e.status_code == 400
