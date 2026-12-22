"""Convert public Samruk responses into stable tender records."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

ORIGIN = "https://zakup.sk.kz"
ALMATY = ZoneInfo("Asia/Almaty")
METHODS = {
    "OT": "Открытый тендер",
    "OTP": "Открытый тендер на понижение",
    "OTOU": "Открытый тендер с ограниченным участием",
    "ZCP": "Запрос ценовых предложений",
    "CP": "Запрос ценовых предложений",
    "ZCPD": "Запрос ценовых предложений на понижение",
    "IO": "Из одного источника",
}
# Filter values from the public portal's advert status selector.
ADVERT_FILTERS = (
    "ALL", "PUBLISHED", "PROPOSED", "PUBLISHED_SUPPLEMENT", "PROPOSED_SUPPLEMENT",
    "PUBLISHED_AUCTION", "AUCTION", "PURCHASING_APPROVE", "DISCUSSION_PUBLISHED",
    "DISCUSSION_REVIEW_INITIATOR", "DISCUSSION_REVIEW_OPERATOR",
    "DISCUSSION_REVIEW_OMBUDSMAN", "DISCUSSION_CLOSED", "CORRECTION_INITIATOR",
    "CORRECTION_OPERATOR", "OPENING", "CANCELLED", "REVIEW", "CLOSED",
    "CLOSED_FIRST_STAGE", "SUMMARIZING", "AMENDING", "AMENDED", "NEGOTIATION",
    "PUBLISHED_ADDITIONAL_PRICE",
)
STATUS_LABELS = {
    "PUBLISHED": "Приём заявок (проверить даты)",
    "DISCUSSION_PUBLISHED": "Предварительное обсуждение опубликовано",
    "DISCUSSION_CLOSED": "Предварительное обсуждение завершено",
    "UNDER_CONSIDERATION_APPROVER": "На согласовании после обсуждения",
    "PURCHASING_APPROVE": "Согласование",
    "DISCUSSION_REVIEW_INITIATOR": "Рассмотрение замечаний инициатором",
    "DISCUSSION_REVIEW_OPERATOR": "Рассмотрение замечаний оператором",
    "DISCUSSION_REVIEW_OMBUDSMAN": "Рассмотрение замечаний омбудсменом",
}


def parse_time(value):
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, timezone.utc).astimezone(ALMATY)
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=ALMATY)
    return instant.astimezone(ALMATY)


def radar_time(value):
    instant = parse_time(value)
    return instant.isoformat(timespec="minutes") if instant else None


def amount(row):
    for key in ("sumTruNoNds", "lotSumTotal", "sumNoNds"):
        value = row.get(key)
        if value is not None:
            try:
                number = Decimal(str(value))
                if number.is_finite():
                    return int(number) if number == number.to_integral_value() else float(number)
            except InvalidOperation:
                continue
    raise ValueError(f"Missing budget for Samruk lot {row.get('number', row.get('id'))}")


def lot_location(row):
    for key in ("deliveryLocationRu", "deliveryKatoNameRu", "deliveryAddressRu", "katoFullNameRu"):
        if row.get(key):
            return str(row[key])
    return ""


def candidate(row, now):
    deadline = parse_time(row.get("acceptanceEndDateTime"))
    starts = parse_time(row.get("acceptanceBeginDateTime"))
    if not deadline or deadline <= now or (starts and starts > now):
        return None
    if row.get("advertStatus", "PUBLISHED") != "PUBLISHED":
        return None
    if row.get("lotStatus") and row["lotStatus"] != "PUBLISHED":
        return None

    advert_id = str(row.get("advertId") or row.get("advertNumber") or "")
    announcement = str(row.get("advertNumber") or advert_id)
    lot = str(row.get("number") or row.get("id") or "")
    lot_title = row.get("nameRu") or row.get("nameKk")
    advert_title = row.get("advertNameRu") or row.get("advertNameKk")
    title = lot_title or advert_title
    if advert_title and lot_title and advert_title.casefold() != lot_title.casefold():
        title = f"{advert_title} — {lot_title}"
    if not (advert_id.isdecimal() and announcement and lot and title):
        raise ValueError("Published Samruk lot has no announcement, lot number, or title")

    method = row.get("tenderType", "")
    customer = row.get("customer") or {}
    detail = lot_detail(row)
    return {
        "announcement": announcement,
        "lot": lot,
        "title": title,
        "buyer": (
            row.get("customerNameRu") or customer.get("nameRu")
            or row.get("customerNameKk") or customer.get("nameKk") or ""
        ),
        "location": lot_location(row),
        "budget_kzt": detail["budget_kzt"],
        "tru_code": detail["tru_code"],
        "quantity": detail["quantity"],
        "unit_price_kzt": detail["unit_price_kzt"],
        "characteristics": detail["characteristics"],
        "delivery_days": detail["delivery_days"],
        "method": METHODS.get(method, method),
        "status": "Приём заявок",
        "deadline_almaty": deadline.isoformat(timespec="minutes"),
        "url": f"{ORIGIN}/#/ext(popup:item/{advert_id}/advert)?tabs=advert&tabstatus=active&page=1",
    }


def radar_candidate(row):
    return {
        "announcement": str(row.get("number") or row.get("id")),
        "title": row.get("nameRu") or row.get("nameKk"),
        "buyer": row.get("customerNameRu") or (row.get("customer") or {}).get("nameRu") or "",
        "method": METHODS.get(row.get("tenderType", ""), row.get("tenderType", "")),
        "status": row.get("advertStatus"),
        "status_label": STATUS_LABELS.get(row.get("advertStatus"), row.get("advertStatus")),
        "amount_kzt": row.get("sumTruNoNds", row.get("totalSum", row.get("sum"))),
        "acceptance_start": radar_time(row.get("acceptanceBeginDateTime")),
        "deadline": radar_time(row.get("acceptanceEndDateTime")),
        "discussion_deadline": radar_time((row.get("advertRequirement") or {}).get("discussionEndDateTime")),
        "title_kk": row.get("nameKk"),
        "url": f"{ORIGIN}/#/ext(popup:item/{row.get('id')}/advert)?tabs=advert&page=1",
    }


def lot_detail(row):
    """Lot-level facts from the official card, including non-open statuses."""
    customer = row.get("customer") or {}
    tru = row.get("truHistory") or {}
    schedule = row.get("schedule") or {}
    lot_id = str(row.get("id") or row.get("number"))
    return {
        "announcement": str(row.get("advertNumber") or row.get("advertId")),
        "lot": str(row.get("number") or lot_id),
        "title": row.get("nameRu") or row.get("nameKk"),
        "title_kk": row.get("nameKk"),
        "buyer": row.get("customerNameRu") or customer.get("nameRu") or "",
        "budget_kzt": amount(row),
        "unit_price_kzt": row.get("price"),
        "quantity": row.get("count"),
        "tru_code": tru.get("code"),
        "tru_description": tru.get("detailRu") or tru.get("briefRu"),
        "characteristics": [a.get("nameRu") or a.get("nameKk") for a in (row.get("goodsAttributeList") or [])],
        "delivery_location": lot_location(row),
        "delivery_days": schedule.get("count"),
        "delivery_day_type": (schedule.get("dayType") or {}).get("code"),
        "payment_percent": {p.get("paymentType"): p.get("value") for p in (row.get("paymentConditionList") or [])},
        "status": row.get("advertStatus"),
        "lot_status": row.get("lotStatus"),
        "acceptance_start": radar_time(row.get("acceptanceBeginDateTime")),
        "deadline_almaty": radar_time(row.get("acceptanceEndDateTime")),
        "documents": [{"name": d.get("fileName"), "category": d.get("documentCategory")}
                      for d in (row.get("lotDocuments") or [])],
        "url": f"{ORIGIN}/#/ext(popup:item/{lot_id}/lot)?tabs=lot",
    }
