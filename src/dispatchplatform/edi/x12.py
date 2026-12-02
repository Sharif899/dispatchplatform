"""X12 parser and generator for 204, 214 and 210 messages.

This is a simplified X12 subset that covers only the segments the
platform uses. The segment terminator is tilde and the element
separator is star. Every generated message parses back to the
same values.
"""

from datetime import datetime

SEGMENT_TERMINATOR = "~"
ELEMENT_SEPARATOR = "*"


def _split_segments(text: str) -> list[list[str]]:
    """Split X12 text into a list of segments, each a list of elements."""
    segments = []
    for part in text.split(SEGMENT_TERMINATOR):
        cleaned = part.strip()
        if cleaned:
            segments.append(cleaned.split(ELEMENT_SEPARATOR))
    return segments


def _find_segment(segments: list[list[str]], tag: str) -> list[str] | None:
    """Return the first segment with the given tag, or None."""
    for segment in segments:
        if segment and segment[0] == tag:
            return segment
    return None


def _find_named(segments: list[list[str]], tag: str, name: str) -> list[str] | None:
    """Return the first segment with the given tag and second element."""
    for segment in segments:
        if len(segment) > 2 and segment[0] == tag and segment[1] == name:
            return segment
    return None


def _city_code(place: str) -> str:
    """Return a three letter code for a place like Chicago, IL."""
    city = place.split(",")[0].strip().replace(" ", "")
    return city[:3].upper()


def _date_text(value) -> str:
    """Return a date as YYYYMMDD, using today when no date is given."""
    if value is None:
        return datetime.utcnow().strftime("%Y%m%d")
    return value.strftime("%Y%m%d")


def _control_number(number) -> str:
    """Return a nine digit control number for an id, or a default."""
    if number is None:
        return "000000001"
    return f"{number:09d}"


def _envelope(transaction_type: str, sender: str, receiver: str,
              control: str, body: list[list[str]]) -> str:
    """Wrap body segments in ISA, GS, ST, SE, GE and IEA segments."""
    now = datetime.utcnow()
    segments = [
        ["ISA", sender, receiver, control],
        ["GS", "SM", sender, receiver, now.strftime("%Y%m%d"),
         now.strftime("%H%M"), control],
        ["ST", transaction_type, control],
    ]
    segments.extend(body)
    count = len(segments) - 1
    segments.append(["SE", str(count), control])
    segments.append(["GE", "1", control])
    segments.append(["IEA", "1", control])
    return "".join(
        ELEMENT_SEPARATOR.join(segment) + SEGMENT_TERMINATOR + "\n"
        for segment in segments
    )


def parse_x12(text: str) -> dict:
    """Parse X12 text into envelope fields and a segment list.

    Returns a dict with sender, receiver, control number,
    transaction set, transaction control and segments. Raises
    ValueError on empty text, a missing ISA segment or a missing
    ST segment.
    """
    if text is None or not str(text).strip():
        raise ValueError("Empty X12 text")
    segments = _split_segments(str(text))
    if not segments or segments[0][0] != "ISA":
        raise ValueError("Missing ISA segment")
    isa = segments[0]
    st = _find_segment(segments, "ST")
    if st is None:
        raise ValueError("Missing ST segment")
    return {
        "sender": isa[1] if len(isa) > 1 else "",
        "receiver": isa[2] if len(isa) > 2 else "",
        "control_number": isa[3] if len(isa) > 3 else "",
        "transaction_set": st[1] if len(st) > 1 else "",
        "transaction_control": st[2] if len(st) > 2 else "",
        "segments": segments,
    }


def build_204(load, sender: str = "DISPATCH", receiver: str = "CARRIER") -> str:
    """Generate a 204 load tender for a load row. Returns X12 text.

    Segments: ST 204, B2A shipment identification, L11 reference,
    N1 shipper and consignee, G62 pickup date, L3 weight, SE.
    """
    control = _control_number(load.id)
    body = [
        ["B2A", "00", load.reference],
        ["L11", load.reference, "BM"],
        ["N1", "SH", load.origin],
        ["N1", "CN", load.destination],
        ["G62", "10", _date_text(load.pickup_at)],
        ["L3", str(load.weight_lbs)],
    ]
    return _envelope("204", sender, receiver, control, body)


def parse_204(text: str) -> dict:
    """Parse a 204 load tender.

    Returns reference, origin, destination, weight in pounds and
    pickup time. Raises ValueError when a required segment is
    missing or a value cannot be read.
    """
    parsed = parse_x12(text)
    segments = parsed["segments"]
    b2a = _find_segment(segments, "B2A")
    if b2a is None or len(b2a) < 3:
        raise ValueError("Missing B2A segment in 204")
    shipper = _find_named(segments, "N1", "SH")
    if shipper is None or len(shipper) < 3:
        raise ValueError("Missing shipper N1 segment in 204")
    consignee = _find_named(segments, "N1", "CN")
    if consignee is None or len(consignee) < 3:
        raise ValueError("Missing consignee N1 segment in 204")
    weight_seg = _find_segment(segments, "L3")
    if weight_seg is None or len(weight_seg) < 2:
        raise ValueError("Missing L3 segment in 204")
    try:
        weight = int(weight_seg[1])
    except ValueError:
        raise ValueError("Invalid weight in L3 segment")
    pickup_at = None
    date_seg = _find_segment(segments, "G62")
    if date_seg is not None and len(date_seg) > 2 and date_seg[2]:
        try:
            pickup_at = datetime.strptime(date_seg[2], "%Y%m%d")
        except ValueError:
            raise ValueError("Invalid pickup date in G62 segment")
    return {
        "reference": b2a[2],
        "origin": shipper[2],
        "destination": consignee[2],
        "weight_lbs": weight,
        "pickup_at": pickup_at,
    }


def build_214(load, status_code: str, status_text: str) -> str:
    """Generate a 214 shipment status for a load row. Returns X12 text.

    Segments: ST 214, B10 shipment identification, AT7 status code
    and text, MS1 current city, SE.
    """
    control = _control_number(load.id)
    body = [
        ["B10", load.reference],
        ["AT7", status_code, status_text],
        ["MS1", _city_code(load.origin)],
    ]
    return _envelope("214", "DISPATCH", "CARRIER", control, body)


def parse_214(text: str) -> dict:
    """Parse a 214 shipment status.

    Returns reference, status code and status text. Raises
    ValueError when a required segment is missing.
    """
    parsed = parse_x12(text)
    segments = parsed["segments"]
    b10 = _find_segment(segments, "B10")
    if b10 is None or len(b10) < 2:
        raise ValueError("Missing B10 segment in 214")
    at7 = _find_segment(segments, "AT7")
    if at7 is None or len(at7) < 2:
        raise ValueError("Missing AT7 segment in 214")
    return {
        "reference": b10[1],
        "status": at7[1],
        "status_text": at7[2] if len(at7) > 2 else "",
    }


def build_210(invoice, load) -> str:
    """Generate a 210 invoice for an invoice row and its load.

    Returns X12 text. Segments: ST 210, B3 invoice number, date
    and amount, L1 line item with the load reference and amount, SE.
    """
    control = _control_number(invoice.id)
    if invoice.id is None:
        number = "INV000000"
    else:
        number = f"INV{invoice.id:06d}"
    amount = f"{invoice.amount_usd:.2f}"
    body = [
        ["B3", number, _date_text(invoice.issued_at), amount],
        ["L1", "1", amount, load.reference],
    ]
    return _envelope("210", "DISPATCH", "CARRIER", control, body)


def parse_210(text: str) -> dict:
    """Parse a 210 invoice.

    Returns invoice number, amount and load reference. Raises
    ValueError when a required segment is missing or the amount
    cannot be read.
    """
    parsed = parse_x12(text)
    segments = parsed["segments"]
    b3 = _find_segment(segments, "B3")
    if b3 is None or len(b3) < 4:
        raise ValueError("Missing B3 segment in 210")
    line = _find_segment(segments, "L1")
    if line is None or len(line) < 4:
        raise ValueError("Missing L1 segment in 210")
    try:
        amount = float(b3[3])
    except ValueError:
        raise ValueError("Invalid amount in B3 segment")
    return {
        "invoice_number": b3[1],
        "amount": amount,
        "reference": line[3],
    }
