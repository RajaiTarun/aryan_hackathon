"""Catalogue and stock lookups. The catalogue itself is not retailer-private."""

from __future__ import annotations

import sqlite3

from app.business.errors import NotFound
from app.catalogue.resolver import parse_pack_size
from app.domain.models import Product, StockLevel, StockStatus

# Matches the workbook's own labels: Low stock is 1-15 units, Available is >= 16.
LOW_STOCK_MAX_UNITS = 15


def stock_status(available_units: int) -> StockStatus:
    if available_units <= 0:
        return StockStatus.OUT_OF_STOCK
    if available_units <= LOW_STOCK_MAX_UNITS:
        return StockStatus.LOW
    return StockStatus.AVAILABLE


class Catalogue:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn
        self._products: dict[str, Product] | None = None

    def _load(self) -> dict[str, Product]:
        if self._products is None:
            products = {}
            for r in self._conn.execute("SELECT * FROM products ORDER BY sku_id"):
                pack = parse_pack_size(r["pack_size"])
                products[r["sku_id"]] = Product(
                    sku_id=r["sku_id"], brand=r["brand"], product_name=r["product_name"],
                    pack_size=r["pack_size"], category=r["category"],
                    billing_price_paise=r["billing_price_paise"], mrp_paise=r["mrp_paise"],
                    selling_unit=r["selling_unit"], moq_units=r["moq_units"],
                    pack_amount=pack[0] if pack else None, pack_unit=pack[1] if pack else None,
                )
            self._products = products
        return self._products

    def all(self) -> list[Product]:
        return list(self._load().values())

    def get(self, sku_id: str) -> Product:
        try:
            return self._load()[sku_id]
        except KeyError:
            raise NotFound(f"unknown SKU {sku_id!r}") from None

    def stock_for_distributor(self, distributor_id: str, sku_ids: list[str] | None = None
                              ) -> list[StockLevel]:
        sql = ("SELECT sku_id, available_units, as_of FROM distributor_inventory "
               "WHERE distributor_id = ?")
        params: list = [distributor_id]
        if sku_ids is not None:
            for sku in sku_ids:
                self.get(sku)  # validates SKU IDs; raises NotFound
            sql += f" AND sku_id IN ({','.join('?' * len(sku_ids))})"
            params += list(sku_ids)
        rows = self._conn.execute(sql + " ORDER BY sku_id", params).fetchall()
        return [StockLevel(sku_id=r["sku_id"], available_units=r["available_units"],
                           status=stock_status(r["available_units"]), as_of=r["as_of"])
                for r in rows]
