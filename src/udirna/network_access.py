"""Společné nastavení přístupu pro servisní web a párované klienty."""

from ipaddress import IPv4Address, IPv4Network

from fastapi import Request
from pydantic import Field

from .engine import Engine, Rejected
from .models import StrictModel

PRIVATE_NETWORKS = tuple(IPv4Network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
RESERVED_NETWORKS = tuple(IPv4Network(value) for value in ("10.42.0.0/24", "10.43.0.0/24"))


def valid_vpn(network: IPv4Network, lan: IPv4Network, reserved=RESERVED_NETWORKS) -> bool:
    return (any(network.subnet_of(private) for private in PRIVATE_NETWORKS)
            and not any(network.overlaps(other) for other in (lan, *reserved)))


class NetworkChange(StrictModel):
    vpn: str | None = Field(max_length=18)


class NetworkSetting(NetworkChange):
    lan: str
    can_edit: bool


class NetworkAccess:
    def __init__(self, engine: Engine, lan: IPv4Network, default_vpn: IPv4Network | None, reserved=RESERVED_NETWORKS):
        self.engine, self.lan = engine, lan
        self.reserved = reserved
        self.vpn = engine.store.vpn_network(default_vpn)
        if self.vpn is not None and not valid_vpn(self.vpn, lan, self.reserved):
            self.vpn = None

    def networks(self) -> tuple[IPv4Network, ...]:
        vpn = self.vpn
        return (self.lan,) if vpn is None else (self.lan, vpn)

    def can_edit(self, request: Request) -> bool:
        try:
            return request.client is not None and IPv4Address(request.client.host) in self.lan
        except ValueError:
            return False

    def setting(self, request: Request) -> NetworkSetting:
        vpn = self.vpn
        return NetworkSetting(lan=str(self.lan), vpn=str(vpn) if vpn is not None else None,
                              can_edit=self.can_edit(request))

    def update(self, request: Request, change: NetworkChange) -> NetworkSetting:
        if not self.can_edit(request):
            raise Rejected("Povolenou síť lze měnit jen z domácí sítě.", 403)
        try:
            vpn = IPv4Network(change.vpn) if change.vpn is not None and "/" in change.vpn else None
            if change.vpn is not None and (vpn is None or not valid_vpn(vpn, self.lan, self.reserved)):
                raise ValueError()
        except ValueError as error:
            raise Rejected("Zadej samostatnou privátní síť ve formátu 192.168.200.0/24.", 422) from error
        with self.engine.lock:
            self.engine.store.save_vpn_network(vpn)
            self.vpn = vpn
            return self.setting(request)
