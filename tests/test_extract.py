import pytest

from sales_etl.extract import SalesAPIClient, SourceSchemaError, file_sha256, read_sales_csv


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)

    def json(self):
        return self.payload


def test_fetch_products_follows_pagination(monkeypatch):
    pages = {
        1: [{"id": "P1", "name": "a", "category": "c", "price": 1}],
        2: [{"id": "P2", "name": "b", "category": "c", "price": 2}],
    }
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(params["page"])
        return FakeResponse({"data": pages[params["page"]], "page": params["page"], "total_pages": 2})

    client = SalesAPIClient("http://api.test")
    monkeypatch.setattr(client.session, "get", fake_get)
    df = client.fetch_products()
    assert calls == [1, 2]
    assert df["id"].tolist() == ["P1", "P2"]


def test_fetch_products_rejects_payload_without_required_fields(monkeypatch):
    client = SalesAPIClient("http://api.test")
    monkeypatch.setattr(client.session, "get", lambda *a, **k: FakeResponse({"data": [{"id": "P1"}], "total_pages": 1}))
    with pytest.raises(SourceSchemaError):
        client.fetch_products()


def test_fx_rates_must_include_base(monkeypatch):
    client = SalesAPIClient("http://api.test")
    monkeypatch.setattr(client.session, "get", lambda *a, **k: FakeResponse({"rates": {"EUR": 0.9}}))
    with pytest.raises(SourceSchemaError):
        client.fetch_fx_rates("USD")


def test_api_key_header_is_sent():
    assert SalesAPIClient("http://api.test", api_key="secret").session.headers["X-API-Key"] == "secret"


def test_read_sales_csv_reads_text_and_tags_source(tmp_path):
    path = tmp_path / "sales_2026-12-20.csv"
    path.write_text(
        "order_id,line_no,order_date,customer_id,product_id,quantity,unit_price,currency,"
        "discount_pct,store_id,payment_method,extra\nO1,1,2026-12-20,C1,P1,007,$1.00,usd,,S1,card,x\n"
    )
    df = read_sales_csv(path)
    assert df.loc[0, "quantity"] == "007"  # no premature type coercion
    assert df.loc[0, "discount_pct"] == ""  # blanks stay blank, not NaN
    assert df.loc[0, "source_file"] == path.name
    assert "extra" not in df.columns
    assert len(file_sha256(path)) == 64


def test_read_sales_csv_missing_columns(tmp_path):
    path = tmp_path / "sales_bad.csv"
    path.write_text("order_id,quantity\nO1,1\n")
    with pytest.raises(SourceSchemaError, match="missing required columns"):
        read_sales_csv(path)
