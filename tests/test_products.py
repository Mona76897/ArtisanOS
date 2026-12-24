import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from api import main
from core.products import Product
from core.storage import SQLiteStorage


@pytest.fixture
def store(tmp_path):
    s = SQLiteStorage(tmp_path / "p.db")
    main.app.dependency_overrides[main.get_storage] = lambda: s
    yield s
    main.app.dependency_overrides.clear()


def test_product_cleans_input():
    p = Product(name="  Keychain ", materials_cost=40, hours=0)
    assert p.name == "Keychain" and p.hours is None
    assert Product(name="Bouquet", hours="").hours is None
    with pytest.raises(ValidationError):
        Product(name="  ")
    with pytest.raises(ValidationError):
        Product(name="x", materials_cost=-1)


def test_same_name_updates_instead_of_duplicating(store):
    first = store.save_product(Product(name="Keychain", materials_cost=40, hours=1))
    again = store.save_product(Product(name="keychain", materials_cost=55))
    assert again.id == first.id
    items = store.list_products()
    assert len(items) == 1 and items[0].materials_cost == 55 and items[0].hours is None


def test_list_is_sorted_and_delete_works(store):
    store.save_product(Product(name="Keychain"))
    b = store.save_product(Product(name="Bouquet"))
    assert [p.name for p in store.list_products()] == ["Bouquet", "Keychain"]
    assert store.delete_product(b.id) and not store.delete_product(b.id)


def test_products_api_round_trip(store):
    client = TestClient(main.app)
    assert client.get("/products").json() == []
    saved = client.post("/products", json={"name": "Bouquet", "materials_cost": 300, "hours": 4})
    assert saved.status_code == 200 and saved.json()["hours"] == 4
    assert client.post("/products", json={"name": ""}).status_code == 422
    assert [p["name"] for p in client.get("/products").json()] == ["Bouquet"]
    assert client.delete(f"/products/{saved.json()['id']}").status_code == 204
    assert client.delete("/products/999").status_code == 404
