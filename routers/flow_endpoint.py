import os
import json
import logging
import base64
import re
from typing import Dict, Any, List
from fastapi import APIRouter, Request, Response, HTTPException, Depends
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from database import get_db
import models
from flow_crypto import decrypt_flow_request, encrypt_flow_response

logger = logging.getLogger("flow_endpoint")
router = APIRouter()

# Pricing and catalog constants for Madam G Restaurant
MEAL_PRICES = {
    # Rice meals (All single price ₦1,300)
    "rice_jollof": {"name": "Jollof Rice", "price": 1300},
    "rice_fried": {"name": "Fried Rice", "price": 1300},
    "rice_white": {"name": "White Rice", "price": 1300},
    "rice_mixed": {"name": "Mixed (Fried & Jollof)", "price": 1300},
    "rice_white_beans": {"name": "White Rice and Beans", "price": 1300},
    # Swallows
    "swallow_semo": {"name": "Semo", "price": 700},
    "swallow_fufu": {"name": "Fufu", "price": 700},
    "base_moimoi": {"name": "Moi Moi Base", "price": 1000},
    "base_none": {"name": "No Base Meal", "price": 0},
    # Soups (Ogbono + Egusi mix is same single price ₦200)
    "soup_stew": {"name": "Stew", "price": 0},
    "soup_egusi": {"name": "Egusi Soup", "price": 200},
    "soup_ogbono": {"name": "Ogbono Soup", "price": 200},
    "soup_mixed": {"name": "Mixed (Ogbono & Egusi)", "price": 200},
    "soup_efo": {"name": "Vegetable (Efo Riro)", "price": 500},
    "soup_none": {"name": "No Soup", "price": 0},
    # Proteins
    "chicken_none": {"name": "No Chicken", "price": 0},
    "protein_chicken_small": {"name": "Small Chicken", "price": 3000},
    "protein_chicken_med": {"name": "Medium Chicken", "price": 3500},
    "protein_chicken_big": {"name": "Big Chicken", "price": 4000},
    "fish_none": {"name": "No Fish", "price": 0},
    "protein_fish": {"name": "Fried Fish", "price": 1000},
    # Extras & Sides
    "extra_plantain_1": {"name": "Plantain 1 serv", "price": 500},
    "extra_plantain_2": {"name": "Plantain 2 serv", "price": 1000},
    "extra_moimoi_1": {"name": "Moi Moi 1 wrap", "price": 1000},
    "extra_moimoi_2": {"name": "Moi Moi 2 wraps", "price": 2000},
    "extra_salad": {"name": "Salad", "price": 500},
    "extra_pepper_sauce": {"name": "Pepper Sauce", "price": 200},
    # Drinks
    "drink_coke": {"name": "Coke/Fanta/Sprite", "price": 500},
    "drink_malt": {"name": "Maltina/Amstel", "price": 600},
    "drink_water": {"name": "Water", "price": 300},
    "drink_chivita": {"name": "Chivita Juice", "price": 1500},
    "drink_none": {"name": "No Drink", "price": 0},
}

# Popular pre-designed packs
PREDESIGNED_PACKS = {
    "pack_mixed_special": {
        "title": "Fried & Jollof Combo",
        "description": "Fried & Jollof Rice + Big Beef + Salad",
        "price": 2300,
        "items": ["Mixed (Fried & Jollof) (₦1,300)", "1x Big Beef (₦500)", "Salad (₦500)"]
    },
    "pack_swallow_special": {
        "title": "Swallow Special",
        "description": "1 Wrap Semo + Egusi Soup + 2x Goat Meat",
        "price": 1900,
        "items": ["1 Wrap Semo (₦700)", "Egusi Soup (₦200)", "2x Goat Meat (₦1,000)"]
    },
    "pack_fried_feast": {
        "title": "Rice & Beans Feast",
        "description": "White Rice & Beans + 2x Big Beef + Salad + Coke",
        "price": 3300,
        "items": ["White Rice & Beans (₦1,300)", "Stew (₦0)", "2x Big Beef (₦1,000)", "Salad (₦500)", "Coke (₦500)"]
    },
    "pack_rice_beans": {
        "title": "Rice & Beans Combo",
        "description": "White Rice & Beans + 2x Small Beef + Plantain",
        "price": 2200,
        "items": ["White Rice & Beans (₦1,300)", "Stew (₦0)", "2x Small Beef (₦400)", "Plantain (₦500)"]
    },
    "pack_classic_jollof": {
        "title": "Classic Jollof Pack",
        "description": "Jollof Rice + Medium Chicken + Plantain",
        "price": 5300,
        "items": ["Jollof Rice (₦1,300)", "Medium Chicken (₦3,500)", "Plantain (₦500)"]
    },
}

# Master stock catalog synced between Telegram /stock dashboard and WhatsApp Flow
STOCK_CATALOG: List[Dict[str, Any]] = [
    # Base Meals
    {"key": "rice_jollof", "label": "Jollof Rice (₦1,300)", "short_label": "Jollof Rice", "price": 1300, "category": "Base Meals", "aliases": ["jollof rice", "jollof"]},
    {"key": "rice_fried", "label": "Fried Rice (₦1,300)", "short_label": "Fried Rice", "price": 1300, "category": "Base Meals", "aliases": ["fried rice"]},
    {"key": "rice_white", "label": "White Rice (₦1,300)", "short_label": "White Rice", "price": 1300, "category": "Base Meals", "aliases": ["white rice"]},
    {"key": "rice_white_beans", "label": "White Rice & Beans (₦1,300)", "short_label": "Rice & Beans", "price": 1300, "category": "Base Meals", "aliases": ["white rice and beans", "white rice & beans", "rice and beans", "rice & beans", "beans"]},
    {"key": "swallow_semo", "label": "Semo (₦700)", "short_label": "Semo", "price": 700, "category": "Base Meals", "aliases": ["semo", "semovita"]},
    {"key": "swallow_fufu", "label": "Fufu (₦700)", "short_label": "Fufu", "price": 700, "category": "Base Meals", "aliases": ["fufu", "akpu"]},
    # Soups
    {"key": "soup_stew", "label": "Stew (₦0)", "short_label": "Stew", "price": 0, "category": "Soups", "aliases": ["stew"]},
    {"key": "soup_egusi", "label": "Egusi Soup (₦200)", "short_label": "Egusi Soup", "price": 200, "category": "Soups", "aliases": ["egusi soup", "egusi"]},
    {"key": "soup_ogbono", "label": "Ogbono Soup (₦200)", "short_label": "Ogbono Soup", "price": 200, "category": "Soups", "aliases": ["ogbono soup", "ogbono"]},
    {"key": "soup_efo", "label": "Vegetable/Efo Riro (₦500)", "short_label": "Vegetable / Efo", "price": 500, "category": "Soups", "aliases": ["efo riro", "efo", "vegetable soup", "vegetable", "veggies"]},
    # Proteins
    {"key": "protein_small_beef", "label": "Small Beef (₦200)", "short_label": "Small Beef", "price": 200, "category": "Proteins", "aliases": ["small beef"]},
    {"key": "protein_big_beef", "label": "Big Beef (₦500)", "short_label": "Big Beef", "price": 500, "category": "Proteins", "aliases": ["big beef"]},
    {"key": "protein_egg", "label": "Egg (₦300)", "short_label": "Egg", "price": 300, "category": "Proteins", "aliases": ["boiled egg", "eggs", "egg"]},
    {"key": "protein_goat", "label": "Goat Meat (₦500)", "short_label": "Goat Meat", "price": 500, "category": "Proteins", "aliases": ["goat meat", "goat"]},
    {"key": "protein_chicken_small", "label": "Small Chicken (₦3,000)", "short_label": "Small Chicken", "price": 3000, "category": "Proteins", "aliases": ["small chicken"]},
    {"key": "protein_chicken_med", "label": "Medium Chicken (₦3,500)", "short_label": "Med Chicken", "price": 3500, "category": "Proteins", "aliases": ["medium chicken", "med chicken"]},
    {"key": "protein_chicken_big", "label": "Big Chicken (₦4,000)", "short_label": "Big Chicken", "price": 4000, "category": "Proteins", "aliases": ["big chicken", "large chicken"]},
    {"key": "protein_fish", "label": "Fried Fish (₦1,000)", "short_label": "Fried Fish", "price": 1000, "category": "Proteins", "aliases": ["fried fish", "fish", "titus", "croaker"]},
    # Sides & Extras
    {"key": "side_plantain", "label": "Plantain (₦500)", "short_label": "Plantain", "price": 500, "category": "Sides & Extras", "aliases": ["plantain", "dodo"]},
    {"key": "side_moimoi", "label": "Moi Moi (₦1,000)", "short_label": "Moi Moi", "price": 1000, "category": "Sides & Extras", "aliases": ["moi moi", "moimoi", "moi-moi"]},
    {"key": "side_salad", "label": "Salad (₦500)", "short_label": "Salad", "price": 500, "category": "Sides & Extras", "aliases": ["salad", "coleslaw"]},
    {"key": "side_pepper_soup", "label": "Goat Pepper Soup (₦2,000)", "short_label": "Pepper Soup", "price": 2000, "category": "Sides & Extras", "aliases": ["goat pepper soup", "pepper soup", "peppersoup"]},
    {"key": "side_pepper_sauce", "label": "Pepper Sauce (₦200)", "short_label": "Pepper Sauce", "price": 200, "category": "Sides & Extras", "aliases": ["pepper sauce", "sauce"]},
    # Drinks
    {"key": "drink_water", "label": "Water (₦300)", "short_label": "Water", "price": 300, "category": "Drinks", "aliases": ["bottled water", "water", "mr v"]},
    {"key": "drink_coke", "label": "Coke/Fanta/Sprite (₦500)", "short_label": "Coke/Fanta", "price": 500, "category": "Drinks", "aliases": ["coke", "fanta", "sprite", "soft drink"]},
    {"key": "drink_malt", "label": "Maltina/Amstel (₦600)", "short_label": "Maltina", "price": 600, "category": "Drinks", "aliases": ["maltina", "amstel", "malt"]},
    {"key": "drink_chivita", "label": "Chivita Juice (₦1,500)", "short_label": "Chivita", "price": 1500, "category": "Drinks", "aliases": ["chivita juice", "chivita", "juice"]},
]

STOCK_ITEM_BY_KEY: Dict[str, Dict[str, Any]] = {item["key"]: item for item in STOCK_CATALOG}

PACK_DEPENDENCIES: Dict[str, set[str]] = {
    "pack_mixed_special": {"rice_jollof", "rice_fried", "protein_big_beef", "side_salad"},
    "pack_swallow_special": {"swallow_semo", "soup_egusi", "protein_goat"},
    "pack_fried_feast": {"rice_white_beans", "soup_stew", "protein_big_beef", "side_salad", "drink_coke"},
    "pack_rice_beans": {"rice_white_beans", "soup_stew", "protein_small_beef", "side_plantain"},
    "pack_classic_jollof": {"rice_jollof", "protein_chicken_med", "side_plantain"},
}

PACK_MENU_OPTIONS = [
    {"id": "skip_to_custom", "title": "🛠️ Build Custom Pack", "description": "Customize base, soup, meats & extras"},
    {"id": "bulk_office_order", "title": "📋 Bulk Office Order", "description": "Paste WhatsApp list for all colleagues"},
    {"id": "pack_mixed_special", "title": "Fried & Jollof Combo (₦2,300)", "description": "Fried & Jollof Rice + Big Beef + Salad"},
    {"id": "pack_swallow_special", "title": "Swallow Special (₦1,900)", "description": "1 Wrap Semo + Egusi Soup + 2x Goat Meat"},
    {"id": "pack_fried_feast", "title": "Rice & Beans Feast (₦3,300)", "description": "White Rice & Beans + 2x Big Beef + Salad + Coke"},
    {"id": "pack_rice_beans", "title": "Rice & Beans Combo (₦2,200)", "description": "White Rice & Beans + 2x Small Beef + Plantain"},
    {"id": "pack_classic_jollof", "title": "Classic Jollof (₦5,300)", "description": "Jollof Rice + Med Chicken + Plantain"},
]

BASE_MEAL_FLOW_OPTIONS = [
    {"id": "rice_jollof", "title": "Jollof Rice (₦1,300)"},
    {"id": "rice_fried", "title": "Fried Rice (₦1,300)"},
    {"id": "rice_white", "title": "White Rice (₦1,300)"},
    {"id": "rice_mixed", "title": "Mixed Rice (₦1,300)"},
    {"id": "rice_white_beans", "title": "White Rice & Beans (₦1,300)"},
    {"id": "swallow_semo", "title": "Semo (₦700)"},
    {"id": "swallow_fufu", "title": "Fufu (₦700)"},
    {"id": "base_moimoi", "title": "Moi Moi Base (₦1,000)"},
    {"id": "base_none", "title": "No Base Meal (₦0)"},
]

SOUP_FLOW_OPTIONS = [
    {"id": "soup_stew", "title": "Stew (₦0)"},
    {"id": "soup_egusi", "title": "Egusi Soup (₦200)"},
    {"id": "soup_ogbono", "title": "Ogbono Soup (₦200)"},
    {"id": "soup_mixed", "title": "Mixed Egusi & Ogbono (₦200)"},
    {"id": "soup_efo", "title": "Vegetable/Efo Riro (₦500)"},
    {"id": "soup_none", "title": "No Soup (₦0)"},
]

CHICKEN_FLOW_OPTIONS = [
    {"id": "chicken_none", "title": "None (₦0)"},
    {"id": "protein_chicken_small", "title": "Small Chicken (₦3,000)"},
    {"id": "protein_chicken_med", "title": "Medium Chicken (₦3,500)"},
    {"id": "protein_chicken_big", "title": "Big Chicken (₦4,000)"},
]

FISH_FLOW_OPTIONS = [
    {"id": "fish_none", "title": "None (₦0)"},
    {"id": "protein_fish", "title": "Fried Fish (₦1,000)"},
]

DRINK_FLOW_OPTIONS = [
    {"id": "drink_none", "title": "No Drink (₦0)"},
    {"id": "drink_water", "title": "Water (₦300)"},
    {"id": "drink_coke", "title": "Coke/Fanta/Sprite (₦500)"},
    {"id": "drink_malt", "title": "Maltina/Amstel (₦600)"},
    {"id": "drink_chivita", "title": "Chivita Juice (₦1,500)"},
]


def parse_out_of_stock_raw(raw_json: str | None) -> list[str]:
    """Parses stored out_of_stock_items JSON string into a deduplicated list of catalog keys."""
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
    except Exception:
        parsed = []
    if not isinstance(parsed, list):
        return []
    seen: set[str] = set()
    clean: list[str] = []
    for k in parsed:
        key_str = str(k).strip()
        if key_str and key_str in STOCK_ITEM_BY_KEY and key_str not in seen:
            seen.add(key_str)
            clean.append(key_str)
    return clean


def expand_out_of_stock_set(raw_json: str | None) -> set[str]:
    """Expands out-of-stock keys with composite menu dependencies (mixed rice, moimoi base, mixed soup)."""
    items = set(parse_out_of_stock_raw(raw_json))
    if "rice_jollof" in items or "rice_fried" in items:
        items.add("rice_mixed")
    if "side_moimoi" in items or "base_moimoi" in items:
        items.add("side_moimoi")
        items.add("base_moimoi")
    if "soup_egusi" in items or "soup_ogbono" in items:
        items.add("soup_mixed")
    return items


async def get_restaurant_out_of_stock(db: AsyncSession, restaurant_name: str = "Madam G Restaurant") -> set[str]:
    """Loads expanded out-of-stock item keys for a restaurant from the database."""
    try:
        clean_name = (restaurant_name or "Madam G Restaurant").replace(", Lagos", "").strip()
        stmt = select(models.Restaurants).where(
            (models.Restaurants.name.ilike(f"%{clean_name}%")) |
            (models.Restaurants.slug == clean_name.lower().replace(" ", "_"))
        )
        res = await db.execute(stmt)
        rest = res.scalars().first()
        if not rest:
            res2 = await db.execute(
                select(models.Restaurants).where(models.Restaurants.is_active == True).order_by(models.Restaurants.id.asc())
            )
            rest = res2.scalars().first()
        if not rest:
            return set()
        return expand_out_of_stock_set(getattr(rest, "out_of_stock_items", "[]"))
    except Exception as e:
        logger.warning(f"Failed loading restaurant stock for {restaurant_name}: {e}")
        return set()


def format_out_of_stock_banner(out_of_stock: set[str]) -> str:
    """Formats a customer-facing sold-out notice string."""
    if not out_of_stock:
        return ""
    names = [item["short_label"] for item in STOCK_CATALOG if item["key"] in out_of_stock]
    if not names:
        return ""
    return f"⚠️ *Currently Sold Out:* {', '.join(names)}"


def build_dynamic_flow_stock_data(out_of_stock: set[str]) -> Dict[str, Any]:
    """Builds filtered dropdown data-sources and input visibility flags for WhatsApp Flow screens."""
    pack_options = [
        opt for opt in PACK_MENU_OPTIONS
        if opt["id"] in ("bulk_office_order", "skip_to_custom")
        or not (PACK_DEPENDENCIES.get(opt["id"], set()) & out_of_stock)
    ]
    base_meal_options = [
        opt for opt in BASE_MEAL_FLOW_OPTIONS
        if opt["id"] == "base_none" or opt["id"] not in out_of_stock
    ]
    soup_options = [
        opt for opt in SOUP_FLOW_OPTIONS
        if opt["id"] == "soup_none" or opt["id"] not in out_of_stock
    ]
    chicken_options = [
        opt for opt in CHICKEN_FLOW_OPTIONS
        if opt["id"] == "chicken_none" or opt["id"] not in out_of_stock
    ]
    fish_options = [
        opt for opt in FISH_FLOW_OPTIONS
        if opt["id"] == "fish_none" or opt["id"] not in out_of_stock
    ]
    drink_options = [
        opt for opt in DRINK_FLOW_OPTIONS
        if opt["id"] == "drink_none" or opt["id"] not in out_of_stock
    ]

    banner = format_out_of_stock_banner(out_of_stock)
    stock_notice = banner if banner else "✅ All menu items are currently available!"

    return {
        "schema_v": "dynamic_stock_v1",
        "stock_notice": stock_notice,
        "pack_options": pack_options,
        "base_meal_options": base_meal_options,
        "soup_options": soup_options,
        "chicken_options": chicken_options,
        "fish_options": fish_options,
        "drink_options": drink_options,
        "vis_beef": "protein_small_beef" not in out_of_stock,
        "vis_big_beef": "protein_big_beef" not in out_of_stock,
        "vis_egg": "protein_egg" not in out_of_stock,
        "vis_goat": "protein_goat" not in out_of_stock,
        "vis_plantain": "side_plantain" not in out_of_stock,
        "vis_moimoi": "side_moimoi" not in out_of_stock,
        "vis_salad": "side_salad" not in out_of_stock,
        "vis_pepper_soup": "side_pepper_soup" not in out_of_stock,
        "vis_sauce": "side_pepper_sauce" not in out_of_stock,
    }


def match_stock_items_from_text(raw_text: str) -> list[str]:
    """Matches comma/newline-separated item names or aliases from Telegram commands against STOCK_CATALOG."""
    if not raw_text or not raw_text.strip():
        return []

    raw_tokens = [t.strip().lower() for t in re.split(r'[,;\n]+', raw_text) if t.strip()]
    matched: list[str] = []

    def _add(k: str):
        if k not in matched:
            matched.append(k)

    # Flatten aliases sorted longest-first for unambiguous matching
    alias_pairs: list[tuple[str, str]] = []
    for item in STOCK_CATALOG:
        k = item["key"]
        alias_pairs.append((item["short_label"].lower(), k))
        alias_pairs.append((k.lower(), k))
        for a in item.get("aliases", []):
            alias_pairs.append((a.lower(), k))
    alias_pairs.sort(key=lambda x: len(x[0]), reverse=True)

    for tok in raw_tokens:
        if tok in ("chicken", "all chicken"):
            for ck in ("protein_chicken_small", "protein_chicken_med", "protein_chicken_big"):
                _add(ck)
            continue
        if tok in ("beef", "all beef"):
            _add("protein_small_beef")
            _add("protein_big_beef")
            continue

        # Exact alias or short_label check first
        exact_hit = None
        for alias, key in alias_pairs:
            if tok == alias:
                exact_hit = key
                break
        if exact_hit:
            _add(exact_hit)
            continue

        # Split natural connectors ("and" / "&") if no whole-token exact match (e.g. "jollof and plantain")
        sub_tokens = [s.strip() for s in re.split(r'\s+(?:and|&)\s+', tok) if s.strip()]
        for sub in sub_tokens:
            if sub in ("chicken", "all chicken"):
                for ck in ("protein_chicken_small", "protein_chicken_med", "protein_chicken_big"):
                    _add(ck)
                continue
            if sub in ("beef", "all beef"):
                _add("protein_small_beef")
                _add("protein_big_beef")
                continue

            sub_exact = None
            for alias, key in alias_pairs:
                if sub == alias:
                    sub_exact = key
                    break
            if sub_exact:
                _add(sub_exact)
                continue

            # Whole-word / longest substring fallback inside sub-token
            found = False
            for alias, key in alias_pairs:
                if len(alias) >= 3 and re.search(r'\b' + re.escape(alias) + r'\b', sub):
                    _add(key)
                    found = True
                    break
            if not found:
                for alias, key in alias_pairs:
                    if len(alias) >= 3 and alias in sub:
                        _add(key)
                        break

    return matched

# Load Base64 logo data URI for fast and offline image rendering on mobile WhatsApp
STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
LOGO_THUMB_PATH = os.path.join(STATIC_DIR, "madam_g_logo_thumb.jpg")
LOGO_RAW_PATH = os.path.join(STATIC_DIR, "madam_g_logo.jpg")

LOGO_DATA_URI = "https://fastapiforwhatsappwebhook-production.up.railway.app/static/madam_g_logo.jpg"
for p in [LOGO_THUMB_PATH, LOGO_RAW_PATH]:
    if os.path.exists(p):
        try:
            with open(p, "rb") as f:
                b64_str = base64.b64encode(f.read()).decode("utf-8")
            LOGO_DATA_URI = f"data:image/jpeg;base64,{b64_str}"
            break
        except Exception as e:
            logger.warning(f"Failed to encode logo from {p}: {e}")


def calculate_delivery_fee(pack_count: int) -> int:
    """
    Tiered delivery fee:
    - Up to 9 packs: ₦800
    - 10 to 15 packs: ₦1,000
    - 16 to 24 packs: ₦1,500
    - 25 packs and above: ₦2,000
    """
    if pack_count <= 9:
        return 800
    elif 10 <= pack_count <= 15:
        return 1000
    elif 16 <= pack_count <= 24:
        return 1500
    else:
        return 2000


def calculate_pack_price(pack_data: dict, out_of_stock: set[str] | None = None) -> tuple[int, int, int, list[str]]:
    """Calculates total pack price, unit price, quantity, and item descriptions."""
    unit_price = 0
    items = []
    oos = out_of_stock or set()

    # 1. Base meal
    base_key = pack_data.get("base_meal")
    if base_key and base_key in MEAL_PRICES:
        item = MEAL_PRICES[base_key]
        if base_key != "base_none" and base_key in oos:
            items.append(f"⚠️ {item['name']} (SOLD OUT - ₦0)")
        elif base_key in ["swallow_semo", "swallow_fufu"] or "swallow" in base_key:
            try:
                wraps = int(str(pack_data.get("wrap_qty") or pack_data.get("swallow_wraps") or pack_data.get("semo_qty") or pack_data.get("fufu_qty") or pack_data.get("swallow_qty") or "1").strip())
            except (ValueError, TypeError):
                wraps = 1
            wraps = max(1, wraps)
            cost = wraps * item["price"]
            unit_price += cost
            items.append(f"{wraps} Wrap{'s' if wraps > 1 else ''} {item['name']} (₦{cost:,})")
        else:
            if item["price"] > 0:
                unit_price += item["price"]
                items.append(f"{item['name']} (₦{item['price']:,})")
            elif item["name"] != "No Base Meal":
                items.append(item["name"])

    # 2. Soup choice
    soup_key = pack_data.get("soup")
    if soup_key and soup_key in MEAL_PRICES:
        item = MEAL_PRICES[soup_key]
        if soup_key != "soup_none" and soup_key in oos:
            items.append(f"⚠️ {item['name']} (SOLD OUT - ₦0)")
        elif item["price"] > 0:
            unit_price += item["price"]
            items.append(f"{item['name']} (₦{item['price']:,})")
        elif item["name"] not in ["No Soup"]:
            items.append(item["name"])

    # 3. Protein Quantities
    # Small Beef (₦200/pc)
    try:
        beef_qty = int(str(pack_data.get("beef_qty") or pack_data.get("small_beef_qty") or "0").strip())
    except (ValueError, TypeError):
        beef_qty = 0
    if beef_qty > 0:
        if "protein_small_beef" in oos:
            items.append("⚠️ Small Beef (SOLD OUT - ₦0)")
        else:
            beef_cost = beef_qty * 200
            unit_price += beef_cost
            items.append(f"{beef_qty}x Small Beef (₦{beef_cost:,})")

    # Big Beef (₦500/pc)
    try:
        big_beef_qty = int(str(pack_data.get("big_beef_qty") or "0").strip())
    except (ValueError, TypeError):
        big_beef_qty = 0
    if big_beef_qty > 0:
        if "protein_big_beef" in oos:
            items.append("⚠️ Big Beef (SOLD OUT - ₦0)")
        else:
            big_beef_cost = big_beef_qty * 500
            unit_price += big_beef_cost
            items.append(f"{big_beef_qty}x Big Beef (₦{big_beef_cost:,})")

    # Boiled Egg (₦300/pc)
    try:
        egg_qty = int(str(pack_data.get("egg_qty") or "0").strip())
    except (ValueError, TypeError):
        egg_qty = 0
    if egg_qty > 0:
        if "protein_egg" in oos:
            items.append("⚠️ Egg (SOLD OUT - ₦0)")
        else:
            egg_cost = egg_qty * 300
            unit_price += egg_cost
            items.append(f"{egg_qty}x Egg (₦{egg_cost:,})")

    # Goat Meat (₦500/pc)
    try:
        goat_qty = int(str(pack_data.get("goat_qty") or "0").strip())
    except (ValueError, TypeError):
        goat_qty = 0
    if goat_qty > 0:
        if "protein_goat" in oos:
            items.append("⚠️ Goat Meat (SOLD OUT - ₦0)")
        else:
            goat_cost = goat_qty * 500
            unit_price += goat_cost
            items.append(f"{goat_qty}x Goat Meat (₦{goat_cost:,})")

    # Chicken (Small 3000, Med 3500, Big 4000)
    chicken_key = pack_data.get("chicken")
    if chicken_key and chicken_key in MEAL_PRICES:
        item = MEAL_PRICES[chicken_key]
        if chicken_key != "chicken_none" and chicken_key in oos:
            items.append(f"⚠️ {item['name']} (SOLD OUT - ₦0)")
        elif item["price"] > 0:
            unit_price += item["price"]
            items.append(f"{item['name']} (₦{item['price']:,})")

    # Fish (₦1,000)
    fish_key = pack_data.get("fish")
    if fish_key and fish_key in MEAL_PRICES:
        item = MEAL_PRICES[fish_key]
        if fish_key != "fish_none" and fish_key in oos:
            items.append(f"⚠️ {item['name']} (SOLD OUT - ₦0)")
        elif item["price"] > 0:
            unit_price += item["price"]
            items.append(f"{item['name']} (₦{item['price']:,})")

    # 4. Sides & Extras (Numeric quantities)
    # Plantain (₦500/serv)
    try:
        plantain_qty = int(str(pack_data.get("plantain_qty") or "0").strip())
    except (ValueError, TypeError):
        plantain_qty = 0
    if plantain_qty > 0:
        if "side_plantain" in oos:
            items.append("⚠️ Plantain (SOLD OUT - ₦0)")
        else:
            plantain_cost = plantain_qty * 500
            unit_price += plantain_cost
            items.append(f"{plantain_qty}x Plantain (₦{plantain_cost:,})")

    # Moi Moi (₦1,000/wrap)
    try:
        moimoi_qty = int(str(pack_data.get("moimoi_qty") or "0").strip())
    except (ValueError, TypeError):
        moimoi_qty = 0
    if moimoi_qty > 0:
        if "side_moimoi" in oos:
            items.append("⚠️ Moi Moi (SOLD OUT - ₦0)")
        else:
            moimoi_cost = moimoi_qty * 1000
            unit_price += moimoi_cost
            items.append(f"{moimoi_qty}x Moi Moi (₦{moimoi_cost:,})")

    # Extra Swallow / Semo wraps (₦700/wrap)
    try:
        extra_swallow = int(str(pack_data.get("extra_swallow_qty") or pack_data.get("extra_semo_qty") or pack_data.get("extra_fufu_qty") or "0").strip())
    except (ValueError, TypeError):
        extra_swallow = 0
    if extra_swallow > 0:
        if "swallow_semo" in oos and "swallow_fufu" in oos:
            items.append("⚠️ Extra Swallow (SOLD OUT - ₦0)")
        else:
            es_cost = extra_swallow * 700
            unit_price += es_cost
            items.append(f"{extra_swallow}x Extra Swallow Wrap(s) (₦{es_cost:,})")

    # Salad (₦500/portion)
    try:
        salad_qty = int(str(pack_data.get("salad_qty") or "0").strip())
    except (ValueError, TypeError):
        salad_qty = 0
    if salad_qty > 0:
        if "side_salad" in oos:
            items.append("⚠️ Salad (SOLD OUT - ₦0)")
        else:
            salad_cost = salad_qty * 500
            unit_price += salad_cost
            items.append(f"{salad_qty}x Salad (₦{salad_cost:,})")

    # Goat Meat Pepper Soup (₦2,000/bowl)
    try:
        pepper_soup_qty = int(str(pack_data.get("pepper_soup_qty") or "0").strip())
    except (ValueError, TypeError):
        pepper_soup_qty = 0
    if pepper_soup_qty > 0:
        if "side_pepper_soup" in oos:
            items.append("⚠️ Goat Pepper Soup (SOLD OUT - ₦0)")
        else:
            pepper_soup_cost = pepper_soup_qty * 2000
            unit_price += pepper_soup_cost
            items.append(f"{pepper_soup_qty}x Goat Pepper Soup (₦{pepper_soup_cost:,})")

    # Pepper Sauce (₦200/portion)
    try:
        sauce_qty = int(str(pack_data.get("sauce_qty") or "0").strip())
    except (ValueError, TypeError):
        sauce_qty = 0
    if sauce_qty > 0:
        if "side_pepper_sauce" in oos:
            items.append("⚠️ Pepper Sauce (SOLD OUT - ₦0)")
        else:
            sauce_cost = sauce_qty * 200
            unit_price += sauce_cost
            items.append(f"{sauce_qty}x Pepper Sauce (₦{sauce_cost:,})")

    # Backward compatibility with legacy extras checkbox list
    extras = pack_data.get("extras", [])
    if isinstance(extras, str):
        extras = [extras] if extras else []
    extra_stock_map = {
        "extra_plantain_1": "side_plantain",
        "extra_plantain_2": "side_plantain",
        "extra_moimoi_1": "side_moimoi",
        "extra_moimoi_2": "side_moimoi",
        "extra_salad": "side_salad",
        "extra_pepper_sauce": "side_pepper_sauce",
    }
    for ext_key in extras:
        if ext_key in MEAL_PRICES:
            item = MEAL_PRICES[ext_key]
            if extra_stock_map.get(ext_key) in oos:
                items.append(f"⚠️ {item['name']} (SOLD OUT - ₦0)")
            elif item["price"] > 0:
                unit_price += item["price"]
                items.append(f"{item['name']} (₦{item['price']:,})")

    # 5. Drink
    drink_key = pack_data.get("drink")
    if drink_key and drink_key in MEAL_PRICES:
        item = MEAL_PRICES[drink_key]
        if drink_key != "drink_none" and drink_key in oos:
            items.append(f"⚠️ {item['name']} (SOLD OUT - ₦0)")
        elif item["price"] > 0:
            unit_price += item["price"]
            items.append(f"{item['name']} (₦{item['price']:,})")

    # Pack multiplier
    try:
        multiplier = max(1, int(str(pack_data.get("pack_quantity") or "1").strip()))
    except (ValueError, TypeError):
        multiplier = 1

    total_pack_price = unit_price * multiplier
    return total_pack_price, unit_price, multiplier, items


def estimate_items_price(desc: str) -> tuple[int, list[str]]:
    d = desc.lower()
    total = 0
    detected_items = []

    # Check if this line has "N plates of ..." with items before/after
    # Example: "moimoi, 2 plates of white rice, stew and 3 beef each"
    plate_match = re.search(r'(\d+)\s*(?:plates?|packs?)\s*of\s*(.*?)(?:each)?$', d)
    if plate_match:
        qty_plates = int(plate_match.group(1))
        plate_content = plate_match.group(2)
        before_plates = d[:plate_match.start()].strip(' ,-–—:')

        # Price before_plates (e.g. "moimoi")
        side_price, side_items = (0, [])
        if before_plates:
            side_price, side_items = estimate_items_price(before_plates)

        # Price plate_content (e.g. "white rice, stew and 3 beef")
        plate_unit_price, plate_items = _estimate_single_plate_price(plate_content)

        total_line = side_price + (qty_plates * plate_unit_price)
        all_items = side_items + [f"{qty_plates}x Plate: {', '.join(plate_items)} (₦{qty_plates * plate_unit_price:,})"]
        return total_line, all_items

    # Otherwise, single plate / standard order
    return _estimate_single_plate_price(d)


def _extract_swallows(d: str) -> list[tuple[str, int, int]]:
    """
    Extracts swallow items, wrap counts, and costs (₦700/wrap).
    Handles multiple wraps e.g. '2 wraps of semo', '3 semo', '2 fufu', '1 semo, 1 fufu'.
    """
    results = []
    clean_d = d
    for kw in ["semovita", "semo", "pounded yam", "poundo", "fufu", "eba", "amala", "wheat", "swallow"]:
        pattern = r'\b' + re.escape(kw) + r'\b'
        if re.search(pattern, clean_d):
            # 1. '2 wraps of semo', '2 wraps semo', '2 semo', '2x semo'
            m1 = re.search(r'(\d+)\s*(?:x|-)?\s*(?:wraps?|wrap)?\s*(?:of\s*)?' + re.escape(kw) + r'\b', clean_d)
            if m1:
                wraps = int(m1.group(1))
            else:
                # 2. 'semo 2 wraps', 'semo 2'
                m2 = re.search(re.escape(kw) + r'\s*(?:[-–—:]\s*)?(\d+)\s*(?:wraps?|wrap)?\b', clean_d)
                if m2:
                    wraps = int(m2.group(1))
                else:
                    # 3. '2 wraps' anywhere in line (if not moimoi wrap)
                    m3 = re.search(r'(\d+)\s*(?:wraps?|wrap)\b', clean_d)
                    if m3 and 'moimoi' not in clean_d and 'moi' not in clean_d:
                        wraps = int(m3.group(1))
                    else:
                        wraps = 1
            cost = wraps * 700
            results.append((kw, wraps, cost))
            clean_d = re.sub(pattern, '', clean_d)
    return results


def _estimate_single_plate_price(d: str) -> tuple[int, list[str]]:
    total = 0
    detected_items = []

    # Check if this line is ONLY protein/extras (e.g. "15 beef", "3 chicken")
    has_base = any(k in d for k in ["rice", "semo", "fufu", "swallow", "eba", "amala", "poundo", "moimoi", "moi moi", "moi-moi", "spag", "beans", "plate"])
    swallow_items = _extract_swallows(d)
    has_rice = any(k in d for k in ["rice", "beans"])

    # 1. Base Meals
    if any(k in d for k in ["mixed rice", "fried & jollof", "fried and jollof"]):
        total += 1300
        detected_items.append("Mixed Rice (₦1,300)")
    elif any(k in d for k in ["rice and beans", "rice & beans", "white rice & beans", "white rice and beans", "white rice, beans", "fried rice, beans"]):
        total += 1300
        detected_items.append("Rice & Beans Combo (₦1,300)")
    elif "jollof" in d:
        total += 1300
        detected_items.append("Jollof Rice (₦1,300)")
    elif "fried rice" in d or "fried" in d:
        total += 1300
        detected_items.append("Fried Rice (₦1,300)")
    elif "white rice" in d:
        total += 1300
        detected_items.append("White Rice (₦1,300)")
    elif "rice" in d:
        total += 1300
        detected_items.append("Rice Meal (₦1,300)")
    elif swallow_items and not has_rice:
        for kw, wraps, cost in swallow_items:
            total += cost
            detected_items.append(f"{wraps}x {kw.title()} Wrap{'s' if wraps > 1 else ''} (₦{cost:,})")
    elif any(k in d for k in ["moimoi", "moi moi", "moi-moi"]):
        # Moimoi can serve as base meal
        total += 1000
        detected_items.append("Moi Moi (₦1,000)")
    elif has_base:
        total += 1300
        detected_items.append("Base Meal (₦1,300)")

    # 2. Additional Swallows if rice was already detected as base
    if has_rice and swallow_items:
        for kw, wraps, cost in swallow_items:
            total += cost
            detected_items.append(f"{wraps}x {kw.title()} Wrap{'s' if wraps > 1 else ''} (₦{cost:,})")

    # 3. Additional Moimoi if rice or swallow was already detected as base
    if (has_rice or swallow_items) and any(k in d for k in ["moimoi", "moi moi", "moi-moi"]):
        total += 1000
        detected_items.append("Moi Moi (₦1,000)")

    # 3. Soups
    has_vegetable = any(k in d for k in ["vegetable", "vegetables", "efo"])
    if has_vegetable:
        total += 500
        detected_items.append("Vegetable Soup (₦500)")
    elif "egusi" in d:
        total += 200
        detected_items.append("Egusi Soup (₦200)")
    elif "ogbono" in d:
        total += 200
        detected_items.append("Ogbono Soup (₦200)")

    # 4. Proteins
    # Chicken (₦3,000)
    m = re.search(r'(\d+)\s*(?:x|-)?\s*chicken', d)
    if m:
        qty = int(m.group(1))
        cost = qty * 3000
        total += cost
        detected_items.append(f"{qty}x Chicken (₦{cost:,})")
    elif "chicken" in d:
        total += 3000
        detected_items.append("Chicken (₦3,000)")

    # Fish (₦1,000)
    m = re.search(r'(\d+)\s*(?:x|-)?\s*(?:fish|titus|croaker)', d)
    if m:
        qty = int(m.group(1))
        cost = qty * 1000
        total += cost
        detected_items.append(f"{qty}x Fish (₦{cost:,})")
    elif any(k in d for k in ["fish", "titus", "croaker"]):
        total += 1000
        detected_items.append("Fish (₦1,000)")

    # Assorted (₦1,000)
    m = re.search(r'(\d+)\s*(?:x|-)?\s*assorted', d)
    if m:
        qty = int(m.group(1))
        cost = qty * 1000
        total += cost
        detected_items.append(f"{qty}x Assorted (₦{cost:,})")
    elif "assorted" in d:
        total += 1000
        detected_items.append("Assorted (₦1,000)")

    # Goat Meat (₦500)
    if "pepper soup" not in d and any(k in d for k in ["goat meat", "goat"]):
        m = re.search(r'(\d+)\s*(?:x|-)?\s*goat', d)
        qty = int(m.group(1)) if m else 1
        cost = qty * 500
        total += cost
        detected_items.append(f"{qty}x Goat Meat (₦{cost:,})")

    # Big Beef (₦500) - ONLY if 'big beef' is explicitly mentioned
    m_bb = re.search(r'(\d+)\s*(?:x|-)?\s*big\s*beef', d)
    if m_bb:
        qty = int(m_bb.group(1))
        cost = qty * 500
        total += cost
        detected_items.append(f"{qty}x Big Beef (₦{cost:,})")
    elif "big beef" in d:
        total += 500
        detected_items.append("Big Beef (₦500)")

    # Small Beef / Default Beef (₦200)
    # Any beef without 'big' defaults to ₦200. Ensure 'goat meat' does not trigger 'meat'!
    m_sb = re.search(r'(\d+)\s*(?:x|-)?\s*(?:small\s*beef|beef|meat)\b', d)
    if m_sb and "big" not in d and not ("goat" in d and "beef" not in d):
        qty = int(m_sb.group(1))
        cost = qty * 200
        total += cost
        detected_items.append(f"{qty}x Beef (₦{cost:,})")
    elif (any(k in d for k in ["small beef", "beef"]) or ("meat" in d and "goat" not in d)) and "big" not in d:
        total += 200
        detected_items.append("Beef (₦200)")

    # Egg (₦300)
    m = re.search(r'(\d+)\s*(?:x|-)?\s*eggs?', d)
    if m:
        qty = int(m.group(1))
        cost = qty * 300
        total += cost
        detected_items.append(f"{qty}x Egg (₦{cost:,})")
    elif "egg" in d:
        total += 300
        detected_items.append("Egg (₦300)")

    # 5. Sides & Extras
    # Plantain (₦500)
    m = re.search(r'(\d+)\s*(?:x|-)?\s*plantain', d)
    if m:
        qty = int(m.group(1))
        cost = qty * 500
        total += cost
        detected_items.append(f"{qty}x Plantain (₦{cost:,})")
    elif "plantain" in d or "dodo" in d:
        total += 500
        detected_items.append("Plantain (₦500)")

    # Salad (₦500)
    if "salad" in d:
        total += 500
        detected_items.append("Salad (₦500)")

    # Pepper Sauce (₦300) - Only if NOT "vegetable sauce"
    # "vegetable sauce" is vegetable soup (₦500), not an extra ₦300 sauce!
    if ("pepper sauce" in d or "sauce" in d) and not has_vegetable:
        total += 300
        detected_items.append("Pepper Sauce (₦300)")

    # Goat Pepper soup (₦2,000)
    if "pepper soup" in d or "peppersoup" in d:
        total += 2000
        detected_items.append("Goat Pepper Soup (₦2,000)")

    # 6. Drinks
    if "water" in d:
        m = re.search(r'(\d+)\s*(?:x|-)?\s*water', d)
        qty = int(m.group(1)) if m else 1
        cost = qty * 300
        total += cost
        detected_items.append(f"{qty}x Water (₦{cost:,})")

    if any(k in d for k in ["malt", "maltina", "amstel"]):
        total += 600
        detected_items.append("Maltina (₦600)")
    elif any(k in d for k in ["coke", "fanta", "sprite", "soft drink", "drink"]):
        total += 500
        detected_items.append("Soft Drink (₦500)")

    # Fallback multiplier if simple "2 plates of ..." with no extra side
    if "of" not in d:
        plate_match_simple = re.search(r'(\d+)\s*(?:plates?|packs?)\b', d)
        multiplier = int(plate_match_simple.group(1)) if plate_match_simple else 1
        total *= multiplier

    return total, detected_items


def _detect_sold_out_in_line(desc: str, out_of_stock: set[str]) -> list[tuple[str, str]]:
    """Returns list of (key, short_label) for any sold-out catalog items referenced in a free-text line."""
    if not out_of_stock or not desc:
        return []
    d = desc.lower()
    hits: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in STOCK_CATALOG:
        k = item["key"]
        if k not in out_of_stock:
            continue
        for alias in item.get("aliases", []):
            if len(alias) >= 3 and re.search(r'\b' + re.escape(alias) + r'\b', d):
                if k not in seen:
                    seen.add(k)
                    hits.append((k, item["short_label"]))
                break
    return hits


def _estimate_sold_out_deduction(desc: str, sold_out_hits: list[tuple[str, str]]) -> int:
    """Estimates price portion to deduct when sold-out items are matched in an unpriced bulk line."""
    if not sold_out_hits:
        return 0
    d = desc.lower()
    deduction = 0
    for k, _ in sold_out_hits:
        info = STOCK_ITEM_BY_KEY.get(k)
        if not info:
            continue
        unit_p = info.get("price", 0)
        if unit_p <= 0:
            continue
        # Try quantity extraction for common proteins/swallows
        qty = 1
        for alias in info.get("aliases", []):
            m = re.search(r'(\d+)\s*(?:x|-)?\s*(?:wraps?\s*(?:of\s*)?)?' + re.escape(alias) + r'\b', d)
            if m:
                qty = max(1, int(m.group(1)))
                break
        deduction += unit_p * qty
    return deduction


def parse_bulk_order(raw_text: str, out_of_stock: set[str] | None = None) -> tuple[list[dict], int]:
    lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
    packs = []
    current_person = ""
    subtotal = 0
    oos = out_of_stock or set()

    for line in lines:
        clean_line = line.strip(' *_\t')
        if re.match(r'^(?:food|delivery|grand\s*total|total\s*packs?|subtotal)\b', clean_line, re.IGNORECASE):
            continue

        header_match = re.match(r'^(?:\d+[\.\)]\s*)?([A-Za-z0-9\s]+?)(?:[-–—:]\s*\d+\s*orders?)?:?$', line, re.IGNORECASE)
        is_food_line = any(k in line.lower() for k in ["rice", "semo", "fufu", "beef", "chicken", "fish", "meat", "plantain", "salad", "water", "egg", "soup", "moimoi", "beans", "vegetable"])

        if header_match and not is_food_line:
            current_person = header_match.group(1).strip()
            continue

        free_match = re.search(r'[-–—=:]\s*\*?FREE\*?\s*$', line, re.IGNORECASE)
        if free_match:
            explicit_price = 0
            item_text = line[:free_match.start()].strip(' -–—=:')
        else:
            price_match = re.search(r'[-–—=:]\s*(?:₦|N)?\s*([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{3,6})\s*$', line)
            if price_match:
                price_str = price_match.group(1).replace(',', '')
                try:
                    explicit_price = int(price_str)
                except ValueError:
                    explicit_price = 0
                item_text = line[:price_match.start()].strip(' -–—=:')
            else:
                explicit_price = None
                item_text = line

        person_prefix_match = re.match(r'^(?:\d+[\.\)]\s*)?([A-Za-z]+)\s*[-–—:]\s*(.*)$', item_text)
        if person_prefix_match and not re.match(r'^(?:pack|order)\b', person_prefix_match.group(1), re.IGNORECASE):
            person = person_prefix_match.group(1).strip()
            desc = person_prefix_match.group(2).strip()
        else:
            person = current_person or f"Colleague {len(packs)+1}"
            desc = re.sub(r'^(?:\d+[\.\)]\s*)?', '', item_text).strip(' -–—:')

        if not desc:
            continue

        plate_match = re.search(r'(\d+)\s*(?:plates?|packs?)\b', desc, re.IGNORECASE)
        pack_qty = int(plate_match.group(1)) if plate_match else 1

        if explicit_price is not None:
            price = explicit_price
            _, detected_items = estimate_items_price(desc)
            items_list = detected_items if detected_items else [s.strip() for s in re.split(r',(?![^()]*\))', desc) if s.strip()]
        else:
            estimated_price, detected_items = estimate_items_price(desc)
            price = estimated_price
            items_list = detected_items if detected_items else [s.strip() for s in re.split(r',(?![^()]*\))', desc) if s.strip()]

        if oos:
            sold_out_hits = _detect_sold_out_in_line(desc, oos)
            if sold_out_hits:
                deduction = _estimate_sold_out_deduction(desc, sold_out_hits)
                price = max(0, price - deduction) if price > deduction else 0
                for _, s_label in sold_out_hits:
                    items_list.append(f"⚠️ {s_label} (SOLD OUT - ₦0)")

        subtotal += price
        pack_name = f"{person}: {desc}"
        packs.append({
            "pack_name": pack_name[:35],
            "quantity": pack_qty,
            "unit_price": price // pack_qty if pack_qty > 0 else price,
            "total_price": price,
            "items": items_list,
            "note": f"For {person}"
        })

    return packs, subtotal


def _format_single_item_left_right(raw_item: str) -> list[str]:
    """
    Formats an item string (or comma-separated item string) into vertical bullet lines
    with the item name on the left and its price clearly on the right (e.g. '• 2x Small Beef — ₦400').
    """
    if not raw_item or not str(raw_item).strip():
        return []
    parts = [p.strip() for p in re.split(r',(?![^()]*\))', str(raw_item)) if p.strip()]
    formatted: list[str] = []
    for part in parts:
        clean = re.sub(r'^[•\-\*]\s*', '', part).strip()
        if not clean:
            continue
        m = re.match(r'^(.*?)\s*\((₦[0-9,]+|SOLD OUT\s*-\s*₦0)\)\s*$', clean)
        if m:
            item_name = m.group(1).strip()
            price_str = m.group(2).strip()
            formatted.append(f"• {item_name} — {price_str}")
        elif clean.lower() == "stew":
            formatted.append("• Stew — ₦0")
        else:
            formatted.append(f"• {clean}")
    return formatted


def format_cart_display(cart_packs: list[dict]) -> tuple[str, int]:
    """Formats cart items into vertical per-item lines (item on left, price on right) and computes food subtotal."""
    if not cart_packs:
        return "Your cart is empty.", 0

    lines = []
    subtotal = 0
    for idx, pack in enumerate(cart_packs, 1):
        name = pack.get("pack_name", f"Pack {idx}")
        qty = pack.get("quantity", 1)
        total = pack.get("total_price", 0)
        item_lines: list[str] = []
        for raw_item in pack.get("items", []):
            item_lines.extend(_format_single_item_left_right(raw_item))
        items_block = "\n".join(item_lines) if item_lines else "• Custom Meal"
        note_line = f"\n📝 _Note: {pack['note']}_" if pack.get("note") else ""
        lines.append(f"📦 *{name}* (x{qty}) — ₦{total:,}\n{items_block}{note_line}")
        subtotal += total

    return "\n\n".join(lines), subtotal



def normalize_phone_number(phone: str) -> str:
    if not phone:
        return ""
    clean = re.sub(r'[^\d]', '', str(phone))
    if clean.startswith("0") and len(clean) == 11:
        return "234" + clean[1:]
    if len(clean) == 10 and clean[0] in ['7', '8', '9']:
        return "234" + clean
    return clean


def get_phone_variants(phone: str) -> list[str]:
    if not phone:
        return []
    raw_str = str(phone)
    clean_digits = re.sub(r'[^\d]', '', raw_str)
    variants = set([phone, raw_str, clean_digits])
    if clean_digits:
        variants.add(f"+{clean_digits}")

    canonical = normalize_phone_number(phone)
    if len(canonical) == 13 and canonical.startswith("234"):
        local_fmt = "0" + canonical[3:]
        plus_fmt = "+" + canonical
        raw_fmt = canonical[3:]
        variants.update([canonical, local_fmt, plus_fmt, raw_fmt])
    return [v for v in variants if v]


INVALID_ADDRESS_PLACEHOLDERS = {
    "",
    "customer address",
    "new address",
    "address confirmed at delivery",
    "none",
    "null",
    "dropoff location",
    "pickup location",
    "undefined",
    "n/a",
    "na",
}


def is_valid_delivery_address(addr: str | None) -> bool:
    """Return True if addr is a real delivery address and not a placeholder."""
    if not addr or not isinstance(addr, str):
        return False
    cleaned = addr.strip()
    if len(cleaned) < 5:
        return False
    return cleaned.lower() not in INVALID_ADDRESS_PLACEHOLDERS


async def resolve_customer_details(sender_wa: str, db: AsyncSession) -> tuple[bool, str, str, str]:
    """
    Resolves customer registration status and previous saved address.
    Checks models.User first (with phone variants), then past orders in models.Orders.
    Returns: (is_registered, customer_name, saved_address, saved_phone)
    """
    if not sender_wa:
        return False, "", "", ""

    clean_digits = re.sub(r'[^\d]', '', str(sender_wa))
    clean_last_10 = clean_digits[-10:] if len(clean_digits) >= 10 else clean_digits
    possible_numbers = get_phone_variants(sender_wa)

    is_registered = False
    customer_name = ""
    saved_address = ""
    saved_phone = sender_wa

    # 1. Primary check: models.User table
    try:
        user_stmt = select(models.User).where(
            ((models.User.display_phone_number.in_(possible_numbers)) |
             (models.User.wa_id.in_(possible_numbers)) |
             (models.User.phone_number_id.in_(possible_numbers))) &
            (models.User.is_deleted == False)
        )
        user_res = await db.execute(user_stmt)
        user_obj = user_res.scalars().first()
        if user_obj:
            is_registered = True
            raw_name = (user_obj.name or "").strip()
            if raw_name and raw_name.lower() not in ["customer", "none", "null", "user"]:
                customer_name = raw_name
            # Check address column on User table
            user_addr = getattr(user_obj, "address", None)
            if is_valid_delivery_address(user_addr):
                saved_address = user_addr.strip()
                saved_phone = (user_obj.display_phone_number or user_obj.wa_id or sender_wa).strip()
    except Exception as u_err:
        logger.warning(f"Error querying models.User for {sender_wa}: {u_err}")

    # 2. Secondary check: Query models.Orders if address not stored on User record
    if not saved_address:
        try:
            ord_stmt = (
                select(models.Orders)
                .where(
                    (models.Orders.sender_wa_number.in_(possible_numbers)) |
                    (models.Orders.sender_wa_number.like(f"%{clean_last_10}%"))
                )
                .order_by(models.Orders.created_at.desc())
                .limit(10)
            )
            ord_res = await db.execute(ord_stmt)
            orders = ord_res.scalars().all()

            # Priority 2a: Recent food order dropoff
            for o in orders:
                if o.package_image_id == "FOOD_ORDER":
                    addr = (o.dropoff_location_name or "").strip()
                    if is_valid_delivery_address(addr):
                        saved_address = addr
                        saved_phone = (o.recipient_phone_number or sender_wa).strip()
                        break

            # Priority 2b: Any recent order dropoff
            if not saved_address:
                for o in orders:
                    addr = (o.dropoff_location_name or "").strip()
                    if is_valid_delivery_address(addr):
                        saved_address = addr
                        saved_phone = (o.recipient_phone_number or sender_wa).strip()
                        break

            # Priority 2c: Parcel order pickup location (customer dispatched parcel from their home)
            if not saved_address:
                for o in orders:
                    addr = (o.pickup_location_name or "").strip()
                    if is_valid_delivery_address(addr) and "madam g" not in addr.lower() and "restaurant" not in addr.lower():
                        saved_address = addr
                        saved_phone = (o.recipient_phone_number or sender_wa).strip()
                        break

            # Backfill to user record if user is registered so future lookups are immediate
            if saved_address and is_registered:
                try:
                    await db.execute(
                        update(models.User)
                        .where(
                            (models.User.display_phone_number.in_(possible_numbers)) |
                            (models.User.wa_id.in_(possible_numbers)) |
                            (models.User.phone_number_id.in_(possible_numbers))
                        )
                        .values(address=saved_address)
                    )
                    await db.commit()
                except Exception as bf_err:
                    logger.warning(f"Failed to backfill user.address: {bf_err}")

        except Exception as o_err:
            logger.warning(f"Error querying orders for {sender_wa}: {o_err}")

    return is_registered, customer_name, saved_address, saved_phone


@router.post("/flow/endpoint")
async def flow_endpoint(request: Request, db: AsyncSession = Depends(get_db)):
    """
    Encrypted WhatsApp Flows Interactive Endpoint.
    Handles 'ping', 'INIT', and dynamic multi-screen 'data_exchange' for Food Orders.
    """
    try:
        body = await request.json()
        enc_aes_key = body.get("encrypted_aes_key")
        enc_flow_data = body.get("encrypted_flow_data")
        iv = body.get("initial_vector")

        if not enc_aes_key or not enc_flow_data or not iv:
            raise HTTPException(status_code=400, detail="Missing required encrypted payload fields")

        # Decrypt incoming payload
        decrypted_data, aes_key, iv_bytes = decrypt_flow_request(enc_aes_key, enc_flow_data, iv)
        action = decrypted_data.get("action")
        screen = decrypted_data.get("screen")
        data = decrypted_data.get("data", {})
        flow_token_raw = decrypted_data.get("flow_token", "")

        logger.info(f"Flow request: action={action}, screen={screen}, flow_token={flow_token_raw}")

        # 1. Health check from Meta Flow builder
        if action == "ping":
            resp_payload = {
                "version": "3.0",
                "data": {"status": "active"}
            }
            enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
            return Response(content=enc_response, media_type="text/plain")

        # Handle native Back button action
        if action == "BACK":
            resp_payload = {
                "version": "3.0",
                "data": {"status": "active"}
            }
            enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
            return Response(content=enc_response, media_type="text/plain")

        # Parse flow token data safely (handles dict, JSON string, plain string, int without throwing AttributeError)
        flow_token = {}
        sender_wa = ""
        token_saved_addr = ""
        token_saved_phone = ""
        token_cust_name = ""
        token_is_registered = False

        if isinstance(flow_token_raw, dict):
            flow_token = flow_token_raw
        elif isinstance(flow_token_raw, (str, int)):
            raw_s = str(flow_token_raw).strip()
            if raw_s.startswith("{"):
                try:
                    parsed = json.loads(raw_s)
                    if isinstance(parsed, dict):
                        flow_token = parsed
                    else:
                        sender_wa = str(parsed)
                except Exception:
                    sender_wa = raw_s
            else:
                sender_wa = raw_s

        if isinstance(flow_token, dict):
            sender_wa = str(flow_token.get("sender_wa_number") or flow_token.get("wa_id") or flow_token.get("phone") or sender_wa or "").strip()
            token_saved_addr = str(flow_token.get("saved_address") or flow_token.get("delivery_address") or "").strip()
            token_saved_phone = str(flow_token.get("saved_phone") or flow_token.get("contact_phone") or "").strip()
            token_cust_name = str(flow_token.get("customer_name") or "").strip()
            token_is_registered = bool(flow_token.get("is_registered", False))

        # 2. Opening the Flow (action can be INIT, navigate, or opening data_exchange)
        is_opening_request = (
            action in ["INIT", "navigate"] or
            (action == "data_exchange" and (not screen or screen == "CONFIRM_ADDRESS_SCREEN") and
             not data.get("user_action") and not data.get("selected_pack") and not data.get("base_meal") and
             not data.get("use_previous") and not data.get("bulk_order_text") and not data.get("cart_packs") and
             not data.get("Street_Name_17f2ce") and not data.get("Receivers_Number_eb5784") and
             not data.get("HouseFlat_Number_801bd0"))
        )
        if is_opening_request:
            # Full lookup for registered user and past saved address
            is_reg, cust_name, saved_address, saved_phone = await resolve_customer_details(sender_wa, db)
            out_of_stock_init = await get_restaurant_out_of_stock(db, "Madam G Restaurant")
            init_stock_banner = format_out_of_stock_banner(out_of_stock_init)
            
            # Merge with token data if available
            is_registered = is_reg or token_is_registered
            customer_name = cust_name or token_cust_name
            saved_address = saved_address or token_saved_addr
            saved_phone = saved_phone or token_saved_phone or sender_wa

            has_valid_saved_address = is_valid_delivery_address(saved_address)

            if has_valid_saved_address:
                greeting = f"Welcome back, *{customer_name}*! 🍲" if customer_name else "Welcome back! 🍲"
                address_display = (
                    f"{greeting}\n\n"
                    f"📍 Saved Address:\n{saved_address}\n\n"
                    f"📞 Receiver's Phone: {saved_phone}"
                )
                if init_stock_banner:
                    address_display += f"\n\n{init_stock_banner}"
                resp_payload = {
                    "version": "3.0",
                    "screen": "CONFIRM_ADDRESS_SCREEN",
                    "data": {
                        "has_saved_address": True,
                        "saved_address": saved_address,
                        "saved_phone": saved_phone,
                        "address_display": address_display,
                        "use_previous": "yes"
                    }
                }
            else:
                resp_payload = {
                    "version": "3.0",
                    "screen": "CONFIRM_ADDRESS_SCREEN",
                    "data": {
                        "has_saved_address": False,
                        "saved_address": "New address",
                        "saved_phone": saved_phone or sender_wa or "08000000000",
                        "address_display": "Enter your delivery address below.",
                        "use_previous": "no"
                    }
                }

            enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
            return Response(content=enc_response, media_type="text/plain")

        # 3. DATA_EXCHANGE action (User interacts with screens)
        if action == "data_exchange":
            user_action = data.get("user_action") or ""
            
            # Safe parsing of cart
            current_cart = data.get("cart_packs", [])
            if isinstance(current_cart, str):
                try:
                    current_cart = json.loads(current_cart) if current_cart else []
                except Exception:
                    current_cart = []
            if not isinstance(current_cart, list):
                current_cart = []

            # Extract address fields from previous or current screens
            house_num = data.get("HouseFlat_Number_801bd0") or data.get("screen_0_HouseFlat_Number_0", "")
            street_name = data.get("Street_Name_17f2ce") or data.get("screen_0_Street_Name_1", "")
            if street_name:
                delivery_address = f"{house_num}, {street_name}".strip(", ")
            else:
                delivery_address = data.get("delivery_address") or data.get("saved_address", "")

            contact_phone = (
                data.get("Receivers_Number_eb5784") or 
                data.get("screen_0_Receivers_Number_2") or 
                data.get("contact_phone") or 
                data.get("saved_phone", sender_wa)
            )

            # Extract restaurant
            rest_input = data.get("Restaurants_e39410") or data.get("restaurant", "Madam G Restaurant")
            if isinstance(rest_input, list):
                restaurant = rest_input[0] if rest_input else "Madam G Restaurant"
            else:
                restaurant = str(rest_input)
            if "madam" in restaurant.lower():
                restaurant = "Madam G Restaurant"

            out_of_stock = await get_restaurant_out_of_stock(db, restaurant)
            is_dynamic_flow = (data.get("schema_v") == "dynamic_stock_v1")
            dynamic_stock_data = build_dynamic_flow_stock_data(out_of_stock) if is_dynamic_flow else {}
            stock_banner = format_out_of_stock_banner(out_of_stock)

            PACK_DYNAMIC_KEYS = {"schema_v", "stock_notice", "pack_options"}
            CUSTOM_DYNAMIC_KEYS = {
                "schema_v", "stock_notice",
                "base_meal_options", "soup_options", "chicken_options", "fish_options", "drink_options",
                "vis_beef", "vis_big_beef", "vis_egg", "vis_goat",
                "vis_plantain", "vis_moimoi", "vis_salad", "vis_pepper_soup", "vis_sauce",
            }

            # --- SCREEN: RECOMMEND OR NEW-USER FORM ON CONFIRM_ADDRESS_SCREEN (Address Entry) ---
            if screen == "RECOMMEND" or (
                screen == "CONFIRM_ADDRESS_SCREEN"
                and (data.get("Street_Name_17f2ce") or data.get("Receivers_Number_eb5784") or data.get("HouseFlat_Number_801bd0"))
                and not data.get("use_previous")
            ):
                house_num = (data.get("HouseFlat_Number_801bd0") or data.get("screen_0_HouseFlat_Number_0") or "").strip()
                street_name = (data.get("Street_Name_17f2ce") or data.get("screen_0_Street_Name_1") or "").strip()
                contact_phone = (
                    data.get("Receivers_Number_eb5784") or 
                    data.get("screen_0_Receivers_Number_2") or 
                    data.get("contact_phone") or 
                    sender_wa
                )

                if street_name:
                    if house_num and house_num.lower() not in street_name.lower():
                        delivery_address = f"{house_num}, {street_name}".strip(", ")
                    else:
                        delivery_address = street_name
                elif not delivery_address:
                    delivery_address = house_num or "Customer Address"

                # Persist this address to models.User immediately so it is remembered permanently
                if sender_wa and is_valid_delivery_address(delivery_address):
                    try:
                        variants = get_phone_variants(sender_wa)
                        await db.execute(
                            update(models.User)
                            .where(
                                (models.User.display_phone_number.in_(variants)) |
                                (models.User.wa_id.in_(variants)) |
                                (models.User.phone_number_id.in_(variants))
                            )
                            .values(address=delivery_address)
                        )
                        await db.commit()
                    except Exception as cache_err:
                        logger.warning(f"Failed to cache address for {sender_wa}: {cache_err}")

                resp_payload = {
                    "version": "3.0",
                    "screen": "RATE",
                    "data": {
                        "delivery_address": delivery_address,
                        "contact_phone": contact_phone,
                        "screen_0_HouseFlat_Number_0": house_num,
                        "screen_0_Street_Name_1": street_name or delivery_address,
                        "screen_0_Receivers_Number_2": contact_phone
                    }
                }
                enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
                return Response(content=enc_response, media_type="text/plain")

            # --- SCREEN: CONFIRM_ADDRESS_SCREEN (Returning User Radio Selection) ---
            elif screen == "CONFIRM_ADDRESS_SCREEN":
                use_prev = data.get("use_previous", "yes")
                saved_addr = (data.get("saved_address") or data.get("delivery_address") or delivery_address or "").strip()
                
                # If saved_addr is missing or a placeholder, try resolving from database
                if not is_valid_delivery_address(saved_addr):
                    _, _, db_addr, db_phone = await resolve_customer_details(sender_wa, db)
                    if is_valid_delivery_address(db_addr):
                        saved_addr = db_addr
                        if db_phone:
                            contact_phone = db_phone

                if use_prev == "yes" and is_valid_delivery_address(saved_addr):
                    # Proceed directly to Restaurant selection (RATE) with verified address
                    resp_payload = {
                        "version": "3.0",
                        "screen": "RATE",
                        "data": {
                            "delivery_address": saved_addr,
                            "contact_phone": contact_phone,
                            "screen_0_HouseFlat_Number_0": "",
                            "screen_0_Street_Name_1": saved_addr,
                            "screen_0_Receivers_Number_2": contact_phone
                        }
                    }
                else:
                    # User chose "No, enter new address" OR had no valid address -> navigate to RECOMMEND
                    resp_payload = {
                        "version": "3.0",
                        "screen": "RECOMMEND",
                        "data": {}
                    }
                enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
                return Response(content=enc_response, media_type="text/plain")

            # --- SCREEN: RATE (Pick Restaurant) ---
            elif screen == "RATE":
                rate_data = {
                    "delivery_address": delivery_address,
                    "contact_phone": contact_phone,
                    "restaurant": restaurant,
                    "cart_packs": current_cart
                }
                if is_dynamic_flow:
                    rate_data.update({k: v for k, v in dynamic_stock_data.items() if k in PACK_DYNAMIC_KEYS})
                resp_payload = {
                    "version": "3.0",
                    "screen": "PREDESIGNED_PACKS_SCREEN",
                    "data": rate_data
                }
                enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
                return Response(content=enc_response, media_type="text/plain")

            # --- SCREEN: PREDESIGNED_PACKS_SCREEN ---
            elif screen == "PREDESIGNED_PACKS_SCREEN":
                combo_key = data.get("selected_pack", "skip_to_custom")
                if combo_key == "bulk_office_order":
                    # Navigate to Bulk Office Order screen
                    resp_payload = {
                        "version": "3.0",
                        "screen": "BULK_ORDER_SCREEN",
                        "data": {
                            "restaurant": restaurant,
                            "delivery_address": delivery_address,
                            "contact_phone": contact_phone,
                            "cart_packs": current_cart
                        }
                    }
                elif combo_key == "skip_to_custom" or user_action == "switch_to_custom":
                    # Navigate to Custom Pack 1
                    custom_data = {
                        "restaurant": restaurant,
                        "delivery_address": delivery_address,
                        "contact_phone": contact_phone,
                        "cart_packs": current_cart
                    }
                    if is_dynamic_flow:
                        custom_data.update({k: v for k, v in dynamic_stock_data.items() if k in CUSTOM_DYNAMIC_KEYS})
                    resp_payload = {
                        "version": "3.0",
                        "screen": "BUILD_CUSTOM_PACK_SCREEN",
                        "data": custom_data
                    }
                else:
                    combo_info = PREDESIGNED_PACKS.get(combo_key, PREDESIGNED_PACKS["pack_classic_jollof"])
                    try:
                        qty = max(1, int(str(data.get("pack_quantity") or "1").strip()))
                    except (ValueError, TypeError):
                        qty = 1
                    pack_note = (data.get("pack_note") or "").strip()

                    pack_items = list(combo_info["items"])
                    missing_keys = PACK_DEPENDENCIES.get(combo_key, set()) & out_of_stock
                    if missing_keys:
                        missing_labels = [STOCK_ITEM_BY_KEY[k]["short_label"] for k in sorted(missing_keys) if k in STOCK_ITEM_BY_KEY]
                        if missing_labels:
                            pack_items.append(f"⚠️ SOLD OUT ingredient(s): {', '.join(missing_labels)}")

                    new_pack = {
                        "pack_name": combo_info["title"],
                        "quantity": qty,
                        "unit_price": combo_info["price"],
                        "total_price": combo_info["price"] * qty,
                        "items": pack_items,
                        "note": pack_note
                    }
                    current_cart.append(new_pack)

                    cart_text, subtotal = format_cart_display(current_cart)
                    cart_display = f"{cart_text}\n\n{stock_banner}" if stock_banner else cart_text
                    total_pack_count = sum(p.get("quantity", 1) for p in current_cart) or 1
                    delivery_fee = calculate_delivery_fee(total_pack_count)
                    grand_total = subtotal + delivery_fee
                    totals_display = (
                        f"💳 *Grand Total: ₦{grand_total:,}*\n"
                        f"💵 Food: ₦{subtotal:,}  |  🛵 Delivery ({total_pack_count} pk{'s' if total_pack_count > 1 else ''}): ₦{delivery_fee:,}"
                    )

                    resp_payload = {
                        "version": "3.0",
                        "screen": "CART_REVIEW_SCREEN",
                        "data": {
                            "delivery_address": delivery_address,
                            "contact_phone": contact_phone,
                            "restaurant": restaurant,
                            "cart_packs": current_cart,
                            "cart_display": cart_display,
                            "totals_display": totals_display
                        }
                    }
                enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
                return Response(content=enc_response, media_type="text/plain")

            # --- SCREEN: BULK_ORDER_SCREEN (Paste Office List) ---
            elif screen == "BULK_ORDER_SCREEN":
                bulk_parts = [
                    str(data.get("bulk_order_text") or "").strip(),
                    str(data.get("bulk_order_text_2") or "").strip(),
                    str(data.get("bulk_order_text_3") or "").strip()
                ]
                bulk_text = "\n".join([p for p in bulk_parts if p and p.lower() not in ["null", "none"]]).strip()
                bulk_packs, bulk_total = parse_bulk_order(bulk_text, out_of_stock=out_of_stock)

                if bulk_packs:
                    current_cart.extend(bulk_packs)
                else:
                    current_cart.append({
                        "pack_name": "Bulk Office Order",
                        "quantity": 1,
                        "unit_price": bulk_total or 2500,
                        "total_price": bulk_total or 2500,
                        "items": [bulk_text] if bulk_text else ["Office Bulk Order"],
                        "note": "Office Bulk Order"
                    })

                cart_text, subtotal = format_cart_display(current_cart)
                cart_display = f"{cart_text}\n\n{stock_banner}" if stock_banner else cart_text
                total_pack_count = sum(p.get("quantity", 1) for p in current_cart) or 1
                delivery_fee = calculate_delivery_fee(total_pack_count)
                grand_total = subtotal + delivery_fee
                totals_display = (
                    f"💳 *Grand Total: ₦{grand_total:,}*\n"
                    f"💵 Food: ₦{subtotal:,}  |  🛵 Delivery ({total_pack_count} pk{'s' if total_pack_count > 1 else ''}): ₦{delivery_fee:,}"
                )

                resp_payload = {
                    "version": "3.0",
                    "screen": "CART_REVIEW_SCREEN",
                    "data": {
                        "restaurant": restaurant,
                        "delivery_address": delivery_address,
                        "contact_phone": contact_phone,
                        "cart_packs": current_cart,
                        "cart_display": cart_display,
                        "totals_display": totals_display
                    }
                }
                enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
                return Response(content=enc_response, media_type="text/plain")

            # --- SCREENS: CUSTOM PACK BUILDERS (Pack 1, 2, 3) ---
            elif screen in ["BUILD_CUSTOM_PACK_SCREEN", "BUILD_CUSTOM_PACK_TWO", "BUILD_CUSTOM_PACK_THREE"]:
                pack_idx = len(current_cart) + 1
                pack_note = (data.get("pack_note") or "").strip()
                pack_total, unit_price, qty, items_list = calculate_pack_price(data, out_of_stock=out_of_stock)

                pack_title = f"Pack {pack_idx}"
                if pack_note:
                    pack_title = f"Pack {pack_idx} ({pack_note[:15]})"

                new_pack = {
                    "pack_name": pack_title,
                    "quantity": qty,
                    "unit_price": unit_price,
                    "total_price": pack_total,
                    "items": items_list,
                    "note": pack_note
                }
                current_cart.append(new_pack)

                cart_text, subtotal = format_cart_display(current_cart)
                cart_display = f"{cart_text}\n\n{stock_banner}" if stock_banner else cart_text
                total_pack_count = sum(p.get("quantity", 1) for p in current_cart) or 1
                delivery_fee = calculate_delivery_fee(total_pack_count)
                grand_total = subtotal + delivery_fee
                totals_display = (
                    f"💳 *Grand Total: ₦{grand_total:,}*\n"
                    f"💵 Food: ₦{subtotal:,}  |  🛵 Delivery ({total_pack_count} pk{'s' if total_pack_count > 1 else ''}): ₦{delivery_fee:,}"
                )

                next_action = data.get("next_action")
                if next_action == "add_another":
                    next_screen_map = {
                        "BUILD_CUSTOM_PACK_SCREEN": "BUILD_CUSTOM_PACK_TWO",
                        "BUILD_CUSTOM_PACK_TWO": "BUILD_CUSTOM_PACK_THREE"
                    }
                    target_screen = next_screen_map.get(screen, "CART_REVIEW_SCREEN")
                    target_data = {
                        "restaurant": restaurant,
                        "delivery_address": delivery_address,
                        "contact_phone": contact_phone,
                        "cart_packs": current_cart
                    }
                    if target_screen == "CART_REVIEW_SCREEN":
                        target_data["cart_display"] = cart_display
                        target_data["totals_display"] = totals_display
                    elif is_dynamic_flow:
                        target_data.update({k: v for k, v in dynamic_stock_data.items() if k in CUSTOM_DYNAMIC_KEYS})
                    resp_payload = {
                        "version": "3.0",
                        "screen": target_screen,
                        "data": target_data
                    }
                else:
                    resp_payload = {
                        "version": "3.0",
                        "screen": "CART_REVIEW_SCREEN",
                        "data": {
                            "restaurant": restaurant,
                            "delivery_address": delivery_address,
                            "contact_phone": contact_phone,
                            "cart_packs": current_cart,
                            "cart_display": cart_display,
                            "totals_display": totals_display
                        }
                    }
                enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
                return Response(content=enc_response, media_type="text/plain")

            # --- SCREEN: CART_REVIEW_SCREEN ---
            elif screen == "CART_REVIEW_SCREEN":
                cart_text, subtotal = format_cart_display(current_cart)
                total_pack_count = sum(p.get("quantity", 1) for p in current_cart) or 1
                delivery_fee = calculate_delivery_fee(total_pack_count)
                grand_total = subtotal + delivery_fee
                final_address = delivery_address or street_name or data.get("saved_address") or ""
                if not is_valid_delivery_address(final_address):
                    _, _, db_addr, _ = await resolve_customer_details(sender_wa, db)
                    final_address = db_addr if is_valid_delivery_address(db_addr) else "Address confirmed at delivery"

                confirm_display = (
                    f"📋 *Order Breakdown ({total_pack_count} pack{'s' if total_pack_count > 1 else ''}):*\n"
                    f"{cart_text}\n\n"
                    f"📍 *Delivery:* {final_address}\n"
                    f"📞 *Receiver:* {contact_phone}\n"
                    f"🍲 *Restaurant:* {restaurant}\n"
                    f"💵 *Food Subtotal:* ₦{subtotal:,}\n"
                    f"🛵 *Delivery Fee:* ₦{delivery_fee:,}\n"
                    f"💳 *Grand Total:* *₦{grand_total:,}*"
                )

                persisted_address = final_address if is_valid_delivery_address(final_address) else ""
                resp_payload = {
                    "version": "3.0",
                    "screen": "screen_itnvpz",
                    "data": {
                        "delivery_address": persisted_address,
                        "contact_phone": contact_phone,
                        "restaurant": restaurant,
                        "subtotal": subtotal,
                        "delivery_fee": delivery_fee,
                        "total_amount": grand_total,
                        "cart_summary": cart_text,
                        "confirm_display": confirm_display,
                        "screen_1_Restaurants_0": [restaurant],
                        "screen_0_HouseFlat_Number_0": house_num,
                        "screen_0_Street_Name_1": street_name or persisted_address,
                        "screen_0_Receivers_Number_2": contact_phone
                    }
                }
                enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
                return Response(content=enc_response, media_type="text/plain")

        # Fallback (Safe default routing to address input screen if something was unexpected)
        resp_payload = {
            "version": "3.0",
            "screen": "RECOMMEND",
            "data": {}
        }
        enc_response = encrypt_flow_response(resp_payload, aes_key, iv_bytes)
        return Response(content=enc_response, media_type="text/plain")

    except Exception as e:
        logger.error(f"Flow endpoint error: {e}", exc_info=True)
        raise HTTPException(status_code=421, detail=str(e))
