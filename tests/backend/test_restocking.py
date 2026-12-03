"""
Tests for restocking order API endpoints.
"""
from datetime import date, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def clear_restocking_orders():
    """Reset the in-memory restocking order store around each test."""
    main.restocking_orders.clear()
    yield
    main.restocking_orders.clear()


def forecast_by_sku(client):
    return {f["item_sku"]: f for f in client.get("/api/demand").json()}


class TestRestockingEndpoints:
    """Test suite for restocking-related endpoints."""

    def test_demand_forecasts_include_pricing_fields(self, client):
        """Test that every forecast has a unit cost and lead time for budgeting."""
        response = client.get("/api/demand")
        assert response.status_code == 200

        for forecast in response.json():
            assert isinstance(forecast["unit_cost"], (int, float))
            assert forecast["unit_cost"] > 0
            assert isinstance(forecast["lead_time_days"], int)
            assert forecast["lead_time_days"] > 0

    def test_get_restocking_orders_empty(self, client):
        """Test that no orders exist before any are submitted."""
        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restocking_order(self, client):
        """Test creating an order prices items on the server and uses max lead time."""
        forecasts = forecast_by_sku(client)
        payload = {
            "budget": 5000,
            "items": [
                {"item_sku": "WDG-001", "quantity": 10},
                {"item_sku": "MTR-304", "quantity": 2},
            ],
        }
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["order_number"] == "RST-0001"
        assert order["status"] == "Submitted"
        assert order["budget"] == 5000
        assert len(order["items"]) == 2

        expected_total = round(
            10 * forecasts["WDG-001"]["unit_cost"] + 2 * forecasts["MTR-304"]["unit_cost"], 2
        )
        assert order["total_cost"] == pytest.approx(expected_total)

        for item in order["items"]:
            forecast = forecasts[item["item_sku"]]
            assert item["item_name"] == forecast["item_name"]
            assert item["unit_cost"] == forecast["unit_cost"]
            assert item["line_total"] == pytest.approx(item["quantity"] * forecast["unit_cost"])

        expected_lead = max(forecasts["WDG-001"]["lead_time_days"], forecasts["MTR-304"]["lead_time_days"])
        assert order["lead_time_days"] == expected_lead
        assert order["created_date"] == date.today().isoformat()
        assert order["expected_delivery"] == (date.today() + timedelta(days=expected_lead)).isoformat()

    def test_created_orders_listed_newest_first(self, client):
        """Test that submitted orders are returned newest first with sequential numbers."""
        for _ in range(2):
            response = client.post(
                "/api/restocking-orders",
                json={"budget": 1000, "items": [{"item_sku": "GSK-203", "quantity": 5}]},
            )
            assert response.status_code == 201

        orders = client.get("/api/restocking-orders").json()
        assert [o["order_number"] for o in orders] == ["RST-0002", "RST-0001"]

    def test_create_order_unknown_sku(self, client):
        """Test that an unknown SKU is rejected."""
        response = client.post(
            "/api/restocking-orders",
            json={"budget": 1000, "items": [{"item_sku": "NOPE-999", "quantity": 1}]},
        )
        assert response.status_code == 400
        assert "NOPE-999" in response.json()["detail"]

    def test_create_order_empty_items(self, client):
        """Test that an order with no items is rejected."""
        response = client.post("/api/restocking-orders", json={"budget": 1000, "items": []})
        assert response.status_code == 400

    def test_create_order_over_budget(self, client):
        """Test that an order costing more than the budget is rejected and not stored."""
        response = client.post(
            "/api/restocking-orders",
            json={"budget": 100, "items": [{"item_sku": "MTR-304", "quantity": 1}]},
        )
        assert response.status_code == 400
        assert "budget" in response.json()["detail"]
        assert client.get("/api/restocking-orders").json() == []

    @pytest.mark.parametrize("quantity", [0, -5])
    def test_create_order_invalid_quantity(self, client, quantity):
        """Test that non-positive quantities fail validation."""
        response = client.post(
            "/api/restocking-orders",
            json={"budget": 1000, "items": [{"item_sku": "WDG-001", "quantity": quantity}]},
        )
        assert response.status_code == 422
