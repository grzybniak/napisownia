"""Functional tests for the import/export endpoints.

The endpoints are plain (sync) functions, so these tests invoke them
directly with a request object carrying ``app.state.sessionmaker`` — no
httpx / TestClient needed, matching the project's route-table convention.
Covers the user's rules:
  * title/name match => FULL overwrite (metadata + slides / song list / bytes)
  * new => added
  * nothing is ever deleted
  * playlists resolve their songs by title against the library
  * placeholders round-trip as base64 + global default + stub colour
"""

from __future__ import annotations

import base64
import os

import pytest

# PNG 1x1 (smallest valid) so the signature check in add_placeholder passes.
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYPhfDwAAAAEAY2D1KQAAAAFASUVORK5CYII="
)


class _Req:
    def __init__(self, sm):
        self.app = type("A", (), {"state": type("S", (), {"sessionmaker": sm})()})


@pytest.fixture()
def req():
    os.environ["NAPISOWNIA_DB_PATH"] = ":memory:"
    from napisownia.app import build_app

    app = build_app()
    return _Req(app.state.sessionmaker)


# --- SONGS -----------------------------------------------------------------
def test_songs_export_empty(req):
    from napisownia.api import import_export as ie

    out = ie.export_songs(req)
    assert out["count"] == 0 and out["songs"] == []


def test_songs_import_new_and_overwrite(req):
    from napisownia.api import import_export as ie

    payload = {
        "songs": [
            {
                "title": "A",
                "author": "x",
                "slides": [{"text": "v1", "type": "verse"}, {"text": "r1", "type": "chorus"}],
            },
            {"title": "B", "slides": [{"text": "b1", "type": "verse"}]},
        ]
    }
    r = ie.import_songs(req, payload)
    assert r["added"] == 2 and r["updated"] == 0

    # second import with the SAME titles => overwrite, no new rows
    payload2 = {
        "songs": [
            {"title": "A", "author": "changed", "notes": "now", "slides": [{"text": "ONLY", "type": "verse"}]},
            {"title": "B", "slides": [{"text": "b1", "type": "verse"}]},
        ]
    }
    r2 = ie.import_songs(req, payload2)
    assert r2["added"] == 0 and r2["updated"] == 2

    out = ie.export_songs(req)["songs"]
    assert len(out) == 2  # nothing deleted, nothing duplicated
    a = next(s for s in out if s["title"] == "A")
    assert a["author"] == "changed" and a["notes"] == "now"
    assert [sl["text"] for sl in a["slides"]] == ["ONLY"]  # slides replaced


def test_songs_import_skips_blank_title(req):
    from napisownia.api import import_export as ie

    r = ie.import_songs(req, {"songs": [{"title": "  "}, {"title": "C"}]})
    assert r["skipped"] == 1 and r["added"] == 1


def test_songs_payload_validation(req):
    import pytest as _p
    from fastapi import HTTPException

    from napisownia.api import import_export as ie

    with _p.raises(HTTPException) as ei:
        ie.import_songs(req, {"wrong": 1})
    assert ei.value.status_code == 400


# --- PLAYLISTS -------------------------------------------------------------
def test_playlists_resolve_by_title(req):
    from napisownia.api import import_export as ie

    # library first
    ie.import_songs(
        req,
        {
            "songs": [
                {"title": "Song One", "slides": [{"text": "x", "type": "verse"}]},
                {"title": "Song Two", "slides": [{"text": "y", "type": "chorus"}]},
            ]
        },
    )
    r = ie.import_playlists(
        req,
        {
            "events": [
                {
                    "name": "Msza",
                    "date": "2026-01-01",
                    "songs": [
                        {"title": "Song One", "order": 0},
                        {"title": "Song Two", "order": 1},
                        {"title": "Missing Song", "order": 2},
                    ],
                },
            ]
        },
    )
    assert r["added"] == 1
    assert r["songs_linked"] == 2  # the missing one is not linked
    assert "Missing Song" in r["missing_songs"]

    out = ie.export_playlists(req)["events"]
    ev = next(e for e in out if e["name"] == "Msza")
    assert [s["title"] for s in ev["songs"]] == ["Song One", "Song Two"]
    assert ev["date"] == "2026-01-01"


def test_playlists_overwrite(req):
    from napisownia.api import import_export as ie

    ie.import_songs(req, {"songs": [{"title": "A"}, {"title": "B"}, {"title": "C"}]})
    ie.import_playlists(req, {"events": [{"name": "E", "songs": [{"title": "A"}, {"title": "B"}]}]})
    # overwrite the same event with a different song list
    ie.import_playlists(req, {"events": [{"name": "E", "songs": [{"title": "C"}, {"title": "A"}]}]})
    out = ie.export_playlists(req)["events"]
    ev = next(e for e in out if e["name"] == "E")
    assert [s["title"] for s in ev["songs"]] == ["C", "A"]  # replaced, not merged


def test_playlists_export_by_name(req):
    from napisownia.api import import_export as ie

    ie.import_songs(req, {"songs": [{"title": "A"}, {"title": "B"}]})
    ie.import_playlists(
        req,
        {
            "events": [
                {"name": "Msza", "songs": [{"title": "A"}]},
                {"name": "Niedziela", "songs": [{"title": "B"}]},
                {"name": "Adwent", "songs": [{"title": "A"}, {"title": "B"}]},
            ]
        },
    )
    # no name => all three
    assert ie.export_playlists(req)["count"] == 3
    # one name => exactly that playlist, songs resolved
    out = ie.export_playlists(req, name="Msza")
    assert out["count"] == 1 and out["events"][0]["name"] == "Msza"
    # case-insensitive match
    out = ie.export_playlists(req, name="msza")
    assert out["count"] == 1
    # unknown name => zero, not an error
    assert ie.export_playlists(req, name="Nie ma")["count"] == 0
    # blank name falls back to all
    assert ie.export_playlists(req, name="   ")["count"] == 3
    # options endpoint lists every non-empty name, sorted
    names = ie.playlist_options(req)["names"]
    assert names == ["Adwent", "Msza", "Niedziela"]


def test_playlists_options_empty(req):
    from napisownia.api import import_export as ie

    assert ie.playlist_options(req)["names"] == []


# --- PLACEHOLDERS ----------------------------------------------------------
def test_placeholders_roundtrip(req):
    from napisownia.api import import_export as ie

    b64 = base64.b64encode(_PNG).decode("ascii")
    r = ie.import_placeholders(
        req,
        {
            "images": [
                {"name": "Zaślepka 1", "mime": "image/png", "size": len(_PNG), "data_b64": b64},
                {"name": "Zaślepka 2", "mime": "image/png", "size": len(_PNG), "data_b64": b64},
            ],
            "global_default_name": "Zaślepka 1",
            "stub_color": "#123456",
        },
    )
    assert r["added"] == 2 and r["global_default"] == "Zaślepka 1"

    out = ie.export_placeholders(req)
    assert out["count"] == 2
    assert out["global_default_name"] == "Zaślepka 1"
    assert out["stub_color"] == "#123456"
    z1 = next(im for im in out["images"] if im["name"] == "Zaślepka 1")
    assert base64.b64decode(z1["data_b64"]) == _PNG  # bytes round-trip

    # overwrite by name => bytes replaced, count unchanged
    big = base64.b64encode(b"\x89PNG\r\n" + b"0" * 32).decode("ascii")
    r2 = ie.import_placeholders(
        req, {"images": [{"name": "Zaślepka 1", "mime": "image/png", "size": 38, "data_b64": big}]}
    )
    assert r2["updated"] == 1
    assert ie.export_placeholders(req)["count"] == 2  # nothing deleted


def test_placeholders_import_persists_without_global_default(req):
    # Regression: commit used to live only inside the gname branch, so an
    # import carrying images but NO global_default_name silently rolled back
    # every image write (export returned 0).
    from napisownia.api import import_export as ie

    b64 = base64.b64encode(_PNG).decode("ascii")
    r = ie.import_placeholders(
        req, {"images": [{"name": "Only", "mime": "image/png", "size": len(_PNG), "data_b64": b64}]}
    )
    assert r["added"] == 1 and r["global_default"] is None
    assert ie.export_placeholders(req)["count"] == 1


def test_placeholders_malformed_b64_skips_not_500(req):
    from napisownia.api import import_export as ie

    good = base64.b64encode(_PNG).decode("ascii")
    r = ie.import_placeholders(
        req,
        {
            "images": [
                {"name": "OK", "mime": "image/png", "data_b64": good},
                {"name": "Złe B64", "mime": "image/png", "data_b64": "not-valid-b64!!!$$$"},
            ]
        },
    )
    # one good row added, the malformed one skipped — no exception, no 500
    assert r["added"] == 1 and r["skipped"] == 1
    out = ie.export_placeholders(req)
    assert out["count"] == 1
    assert next(im["name"] for im in out["images"]) == "OK"


def test_placeholders_payload_validation(req):
    import pytest as _p
    from fastapi import HTTPException

    from napisownia.api import import_export as ie

    with _p.raises(HTTPException) as ei:
        ie.import_placeholders(req, {"bad": 1})
    assert ei.value.status_code == 400


def test_routes_registered():
    os.environ["NAPISOWNIA_DB_PATH"] = ":memory:"
    from test_app_smoke import _all_paths

    from napisownia.app import build_app

    paths = _all_paths(build_app())
    for p in (
        "/api/export/songs",
        "/api/import/songs",
        "/api/export/playlists",
        "/api/import/playlists",
        "/api/export/placeholders",
        "/api/import/placeholders",
    ):
        assert p in paths, f"missing {p}"
    assert "/api/playlists/options" in paths
