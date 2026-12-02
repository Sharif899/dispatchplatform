"""Database models for the dispatch platform."""

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import declarative_base, relationship


Base = declarative_base()


class Hub(Base):
    """A freight hub where trucks are based and loads are handled."""

    __tablename__ = "hubs"

    id = Column(Integer, primary_key=True)
    code = Column(String, unique=True, nullable=False)
    name = Column(String, nullable=False)
    city = Column(String, nullable=False)
    state = Column(String, nullable=False)
    timezone = Column(String, default="America/Chicago", nullable=False)
    is_pilot = Column(Boolean, default=False, nullable=False)
    status = Column(String, default="active", nullable=False)

    trucks = relationship("Truck", back_populates="hub")

    def __repr__(self) -> str:
        return f"Hub(id={self.id!r}, code={self.code!r})"


class Carrier(Base):
    """A carrier company that hauls loads."""

    __tablename__ = "carriers"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    mc_number = Column(String, unique=True, nullable=False)
    lanes = Column(String, nullable=False)
    equipment = Column(String, default='["dry_van"]', server_default='["dry_van"]', nullable=False)
    capacity_trucks = Column(Integer, default=0, nullable=False)
    rate_per_mile = Column(Float, default=0.0, nullable=False)
    compliance_status = Column(String, default="compliant", nullable=False)
    active = Column(Boolean, default=True, nullable=False)

    trucks = relationship("Truck", back_populates="carrier")
    drivers = relationship("Driver", back_populates="carrier")

    def __repr__(self) -> str:
        return f"Carrier(id={self.id!r}, name={self.name!r})"


class Truck(Base):
    """A truck in the fleet, with its latest known position."""

    __tablename__ = "trucks"

    id = Column(Integer, primary_key=True)
    unit_number = Column(String, unique=True, nullable=False)
    carrier_id = Column(Integer, ForeignKey("carriers.id"), nullable=False)
    hub_id = Column(Integer, ForeignKey("hubs.id"), nullable=True)
    status = Column(String, default="available", nullable=False)
    lat = Column(Float, nullable=True)
    lng = Column(Float, nullable=True)
    speed_mph = Column(Float, default=0.0, nullable=False)
    heading = Column(Float, default=0.0, nullable=False)
    last_update = Column(DateTime, nullable=True)

    carrier = relationship("Carrier", back_populates="trucks")
    hub = relationship("Hub", back_populates="trucks")
    positions = relationship("Position", back_populates="truck")
    drivers = relationship("Driver", back_populates="truck")

    def __repr__(self) -> str:
        return f"Truck(id={self.id!r}, unit_number={self.unit_number!r})"


class Position(Base):
    """One GPS fix for a truck."""

    __tablename__ = "positions"

    id = Column(Integer, primary_key=True)
    truck_id = Column(Integer, ForeignKey("trucks.id"), nullable=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    speed_mph = Column(Float, default=0.0, nullable=False)
    heading = Column(Float, default=0.0, nullable=False)
    recorded_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    truck = relationship("Truck", back_populates="positions")

    def __repr__(self) -> str:
        return f"Position(id={self.id!r}, truck_id={self.truck_id!r})"


class Driver(Base):
    """A driver who hauls loads for a carrier."""

    __tablename__ = "drivers"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    phone = Column(String, nullable=False)
    carrier_id = Column(Integer, ForeignKey("carriers.id"), nullable=False)
    truck_id = Column(Integer, ForeignKey("trucks.id"), nullable=True)
    status = Column(String, default="available", nullable=False)
    hos_hours_remaining = Column(Float, default=11.0, nullable=False)

    carrier = relationship("Carrier", back_populates="drivers")
    truck = relationship("Truck", back_populates="drivers")

    def __repr__(self) -> str:
        return f"Driver(id={self.id!r}, name={self.name!r})"


class Load(Base):
    """A load to be hauled from an origin to a destination."""

    __tablename__ = "loads"

    id = Column(Integer, primary_key=True)
    reference = Column(String, unique=True, nullable=False)
    origin = Column(String, nullable=False)
    destination = Column(String, nullable=False)
    lane = Column(String, nullable=False)
    weight_lbs = Column(Integer, nullable=False)
    rate_usd = Column(Float, nullable=False)
    equipment_required = Column(String, default="dry_van", nullable=False)
    hazmat = Column(Boolean, default=False, nullable=False)
    status = Column(String, default="posted", nullable=False)
    carrier_id = Column(Integer, ForeignKey("carriers.id"), nullable=True)
    truck_id = Column(Integer, ForeignKey("trucks.id"), nullable=True)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True)
    pickup_at = Column(DateTime, nullable=True)
    delivery_at = Column(DateTime, nullable=True)
    idempotency_key = Column(String, unique=True, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    assignments = relationship("Assignment", back_populates="load")
    proofs = relationship("ProofOfDelivery", back_populates="load")
    invoices = relationship("Invoice", back_populates="load")

    def __repr__(self) -> str:
        return f"Load(id={self.id!r}, reference={self.reference!r})"


class Assignment(Base):
    """A match of a load to a carrier, truck and driver."""

    __tablename__ = "assignments"

    id = Column(Integer, primary_key=True)
    load_id = Column(Integer, ForeignKey("loads.id"), nullable=False)
    carrier_id = Column(Integer, ForeignKey("carriers.id"), nullable=False)
    truck_id = Column(Integer, ForeignKey("trucks.id"), nullable=True)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True)
    matched_by = Column(String, nullable=False)
    match_score = Column(Float, nullable=True)
    accepted_at = Column(DateTime, nullable=True)
    matched_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    load = relationship("Load", back_populates="assignments")

    def __repr__(self) -> str:
        return f"Assignment(id={self.id!r}, load_id={self.load_id!r})"


class MatchAttempt(Base):
    """One recorded attempt to match a load, matched or not.

    Unmatched attempts keep the best candidate and the reason it
    fell short, so the match report reads real recorded data and a
    dispatcher can see why a load did not auto assign.
    """

    __tablename__ = "match_attempts"

    id = Column(Integer, primary_key=True)
    load_id = Column(Integer, ForeignKey("loads.id"), nullable=False)
    carrier_id = Column(Integer, ForeignKey("carriers.id"), nullable=True)
    truck_id = Column(Integer, ForeignKey("trucks.id"), nullable=True)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True)
    score = Column(Float, nullable=True)
    matched = Column(Boolean, default=False, nullable=False)
    reason = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self) -> str:
        return f"MatchAttempt(id={self.id!r}, load_id={self.load_id!r})"


class ProofOfDelivery(Base):
    """Proof that a load was delivered, signed by the receiver."""

    __tablename__ = "proofs_of_delivery"

    id = Column(Integer, primary_key=True)
    load_id = Column(Integer, ForeignKey("loads.id"), nullable=False)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=False)
    signed_by = Column(String, nullable=False)
    note = Column(String, nullable=True)
    file_path = Column(String, nullable=True)
    delivered_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    load = relationship("Load", back_populates="proofs")

    def __repr__(self) -> str:
        return f"ProofOfDelivery(id={self.id!r}, load_id={self.load_id!r})"


class EDIMessage(Base):
    """An EDI message sent to or received from a partner."""

    __tablename__ = "edi_messages"

    id = Column(Integer, primary_key=True)
    msg_type = Column(String, nullable=False)
    direction = Column(String, nullable=False)
    payload = Column(String, nullable=False)
    status = Column(String, default="received", nullable=False)
    load_id = Column(Integer, ForeignKey("loads.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    def __repr__(self) -> str:
        return f"EDIMessage(id={self.id!r}, msg_type={self.msg_type!r})"


class Invoice(Base):
    """An invoice for a delivered load."""

    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True)
    load_id = Column(Integer, ForeignKey("loads.id"), nullable=False)
    amount_usd = Column(Float, nullable=False)
    status = Column(String, default="issued", nullable=False)
    quickbooks_ref = Column(String, nullable=True)
    issued_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    load = relationship("Load", back_populates="invoices")

    def __repr__(self) -> str:
        return f"Invoice(id={self.id!r}, load_id={self.load_id!r})"


class User(Base):
    """A user who signs in to the platform."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String, unique=True, nullable=False)
    email = Column(String, unique=True, nullable=False)
    hashed_password = Column(String, nullable=False)
    role = Column(String, nullable=False)
    driver_id = Column(Integer, ForeignKey("drivers.id"), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_login = Column(DateTime, nullable=True)

    audit_logs = relationship("AuditLog", back_populates="user")

    def __repr__(self) -> str:
        return f"User(id={self.id!r}, username={self.username!r})"


class AuditLog(Base):
    """One recorded sensitive action, for audit and SOC 2 evidence."""

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    action = Column(String, nullable=False)
    resource = Column(String, nullable=False)
    resource_id = Column(Integer, nullable=True)
    ip_address = Column(String, nullable=True)
    details = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", back_populates="audit_logs")

    def __repr__(self) -> str:
        return f"AuditLog(id={self.id!r}, action={self.action!r})"
