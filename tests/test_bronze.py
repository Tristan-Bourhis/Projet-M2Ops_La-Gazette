from gazette.bronze import item_id, slugify, write_raw_item


def item(link="https://example.org/a"):
    return {"id": item_id("Ouest-France", link), "source": "Ouest-France", "lien": link}


def test_same_article_gives_same_id():
    assert item_id("Ouest-France", "https://Example.org/a?utm_source=rss#top") == item_id(
        "Ouest-France", "https://example.org/a"
    )


def test_same_link_in_two_sources_gives_two_items():
    assert item_id("Le Monde", "https://example.org/a") != item_id(
        "Ouest-France", "https://example.org/a"
    )


def test_two_passes_zero_duplicate(tmp_path):
    assert write_raw_item(tmp_path, item()) is True
    assert write_raw_item(tmp_path, item()) is False
    assert len(list(tmp_path.rglob("*.json"))) == 1
    assert not list(tmp_path.rglob("*.tmp"))


def test_source_folder_name():
    assert slugify("Dernières Nouvelles d’Alsace") == "dernieres-nouvelles-d-alsace"


def test_share_without_hard_links_still_never_overwrites(tmp_path, monkeypatch):
    """Azure Files (SMB) refuse os.link : repli sur une création exclusive."""
    import os

    def no_link(src, dst):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "link", no_link)
    item = {"id": "abc", "source": "Le Monde", "titre": "Premier"}
    assert write_raw_item(tmp_path, item) is True
    assert write_raw_item(tmp_path, item | {"titre": "Second"}) is False
    files = list((tmp_path / "le-monde").iterdir())
    assert [f.name for f in files] == ["abc.json"]
    assert '"Premier"' in files[0].read_text()
