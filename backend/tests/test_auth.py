from app import auth


def test_no_codes_means_owner(monkeypatch):
    monkeypatch.setattr(auth, "ACCESS_CODE", None)
    monkeypatch.setattr(auth, "ADMIN_CODE", None)
    assert auth.role_for(None) == "admin"


def test_roles(monkeypatch):
    monkeypatch.setattr(auth, "ACCESS_CODE", "friends1")
    monkeypatch.setattr(auth, "ADMIN_CODE", "owner12345")
    assert auth.role_for("friends1") == "contributor"
    assert auth.role_for("owner12345") == "admin"
    assert auth.role_for("wrong") is None
    assert auth.role_for(None) is None
