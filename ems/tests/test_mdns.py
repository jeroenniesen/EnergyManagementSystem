"""mDNS browser (ems.mdns) + HomeWizard mDNS discovery — canned packets only, no network."""
import asyncio
import struct

from ems import advertise, mdns
from ems.discovery import (
    HW_MDNS_V1,
    HW_MDNS_V2,
    discover,
    home_assistant_from_mdns,
    homewizard_from_mdns,
)


def _name(n):
    return mdns._encode_name(n)


def _rr(name, rtype, rdata):
    return _name(name) + struct.pack("!HHIH", rtype, 1, 120, len(rdata)) + rdata


def _txt(**kv):
    out = b""
    for k, v in kv.items():
        item = f"{k}={v}".encode()
        out += bytes([len(item)]) + item
    return out


def _response(service, instance, host, ip, port, txt, *, compress=False):
    """A DNS-SD answer: PTR in answers, SRV/TXT/A in additionals."""
    header = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 3)
    body = b""
    ptr_name = _name(service)
    if compress:
        # PTR target "<label>." + pointer to the service name at offset 12.
        label = instance.split(".")[0].encode()
        target = bytes([len(label)]) + label + b"\xc0\x0c"
    else:
        target = _name(instance)
    body += ptr_name + struct.pack("!HHIH", 12, 1, 120, len(target)) + target
    body += _rr(instance, 33, struct.pack("!HHH", 0, 0, port) + _name(host))
    body += _rr(instance, 16, _txt(**txt))
    body += _rr(host, 1, bytes(int(x) for x in ip.split(".")))
    return header + body


def test_build_query_sets_qu_bit_and_ptr():
    q = mdns.build_query("_hwenergy._tcp.local", query_id=7)
    assert q[:2] == b"\x00\x07"
    qtype, qclass = struct.unpack("!HH", q[-4:])
    assert qtype == 12 and qclass == 0x8001


def test_collect_instances_joins_records():
    pkt = _response(HW_MDNS_V1, "p1meter-ABC._hwenergy._tcp.local", "p1meter-ABC.local",
                    "192.168.1.40", 80,
                    {"product_type": "HWE-P1", "api_enabled": "0", "serial": "abc"})
    [inst] = mdns.collect_instances(HW_MDNS_V1, [pkt])
    assert inst.ipv4 == "192.168.1.40" and inst.port == 80
    assert inst.txt["product_type"] == "HWE-P1" and inst.txt["api_enabled"] == "0"


def test_collect_instances_handles_name_compression():
    pkt = _response(HW_MDNS_V2, "energymeter-1._homewizard._tcp.local", "energymeter-1.local",
                    "10.0.0.8", 443, {"product_type": "HWE-KWH1"}, compress=True)
    [inst] = mdns.collect_instances(HW_MDNS_V2, [pkt])
    assert inst.name == "energymeter-1._homewizard._tcp.local"
    assert inst.ipv4 == "10.0.0.8"


def test_collect_instances_drops_public_addresses_and_garbage():
    public = _response(HW_MDNS_V1, "x._hwenergy._tcp.local", "x.local", "8.8.8.8", 80,
                       {"product_type": "HWE-P1"})
    assert mdns.collect_instances(HW_MDNS_V1, [public, b"\x00\x01garbage", b""]) == []


def test_collect_instances_keeps_only_rfc1918():
    # `is_private` would accept these; the setup save would then refuse them.
    for ip in ("127.0.0.1", "169.254.1.2", "0.0.0.1"):
        pkt = _response(HW_MDNS_V1, "x._hwenergy._tcp.local", "x.local", ip, 80,
                        {"product_type": "HWE-P1"})
        assert mdns.collect_instances(HW_MDNS_V1, [pkt]) == [], ip


def test_parse_rejects_pointer_loops():
    header = struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0)
    looped = header + b"\xc0\x0c"  # pointer to itself
    assert mdns.collect_instances(HW_MDNS_V1, [looped]) == []


def _inst(ip, **txt):
    return mdns.ServiceInstance(name="n", service="s", ipv4=ip, txt=txt)


def test_homewizard_from_mdns_flags_local_api_off():
    devs = homewizard_from_mdns(
        [_inst("192.168.1.40", product_type="HWE-P1", api_enabled="0"),
         _inst("192.168.1.41", product_type="HWE-KWH3", api_enabled="1"),
         _inst("192.168.1.42", product_type="HWE-SKT", api_enabled="1")],  # socket: unused
        [_inst("192.168.1.43", product_type="HWE-KWH1"),          # v2 only ⇒ v1 off
         _inst("192.168.1.41", product_type="HWE-KWH3")])         # also v1-enabled ⇒ readable
    by_ip = {d.ip: d for d in devs}
    assert set(by_ip) == {"192.168.1.40", "192.168.1.41", "192.168.1.43"}
    assert by_ip["192.168.1.40"].needs_local_api and by_ip["192.168.1.40"].kind == "p1"
    assert not by_ip["192.168.1.41"].needs_local_api
    assert by_ip["192.168.1.43"].needs_local_api


def test_discover_merges_mdns_and_sweep_wins():
    async def port_open(ip, port):
        return ip == "192.168.1.40" and port == 80

    async def probe(ip, port):
        return {"product_type": "HWE-P1", "product_name": "P1 meter"}

    def browse(service):
        if service == HW_MDNS_V1:
            return [_inst("192.168.1.40", product_type="HWE-P1", api_enabled="0"),
                    _inst("192.168.1.77", product_type="HWE-KWH1", api_enabled="0")]
        return []

    result = asyncio.run(discover(["192.168.1.0/24"], port_open=port_open, probe=probe,
                                  browse=browse))
    by_ip = {d["ip"]: d for d in result["devices"]}
    assert by_ip["192.168.1.40"]["needs_local_api"] is False  # the sweep read it: usable
    assert by_ip["192.168.1.77"]["needs_local_api"] is True


def test_discover_survives_browse_failure():
    async def port_open(ip, port):
        return False

    def browse(service):
        raise OSError("no multicast")

    result = asyncio.run(discover(["192.168.1.0/24"], port_open=port_open, browse=browse))
    assert result["devices"] == []


# --- Home Assistant suggestions + EMS advertising ----------------------------------------------


def test_home_assistant_prefers_internal_url_and_dedupes_by_uuid():
    a = mdns.ServiceInstance(name="Home._home-assistant._tcp.local", service="s",
                             ipv4="192.168.1.30", port=8123,
                             txt={"location_name": "Thuis", "uuid": "u1", "version": "2026.12.1",
                                  "internal_url": "http://homeassistant.local:8123",
                                  "base_url": "http://192.168.1.30:8123"})
    dup = mdns.ServiceInstance(name="x", service="s", ipv4="192.168.1.30", port=8123,
                               txt={"uuid": "u1"})
    bare = mdns.ServiceInstance(name="y", service="s", ipv4="192.168.1.31", port=8123,
                                txt={"internal_url": "not a url/path"})
    got = home_assistant_from_mdns([a, dup, bare])
    assert got == [
        {"name": "Thuis", "url": "http://homeassistant.local:8123", "version": "2026.12.1"},
        {"name": "Home Assistant", "url": "http://192.168.1.31:8123", "version": ""},
    ]


def test_advertise_command_per_platform():
    which = {"dns-sd": "/usr/bin/dns-sd", "avahi-publish": "/usr/bin/avahi-publish"}.get
    assert advertise.advertise_command(name="EMS", port=8080, platform="darwin", which=which) == [
        "/usr/bin/dns-sd", "-R", "EMS", "_hems._tcp", "local", "8080", "path=/"]
    assert advertise.advertise_command(name="EMS", port=8080, platform="linux", which=which) == [
        "/usr/bin/avahi-publish", "-s", "EMS", "_hems._tcp", "8080", "path=/"]
    assert advertise.advertise_command(
        name="EMS", port=8080, platform="linux", which=lambda _n: None) is None
    assert advertise.advertise_command(name="EMS", port=0, platform="darwin", which=which) is None


def test_advertise_only_when_enabled_and_on_the_lan():
    assert advertise.should_advertise(enabled=True, bind_host="0.0.0.0")
    assert not advertise.should_advertise(enabled=False, bind_host="0.0.0.0")
    assert not advertise.should_advertise(enabled=True, bind_host="127.0.0.1")


def test_advertise_start_never_raises():
    def boom(*_a, **_k):
        raise OSError("no exec")

    which = {"dns-sd": "/usr/bin/dns-sd"}.get
    assert advertise.start(name="EMS", port=8080, popen=boom, platform="darwin",
                           which=which) is None


def test_home_assistant_never_suggests_a_public_or_cloud_url():
    spoof = mdns.ServiceInstance(name="h", service="s", ipv4="192.168.1.30", port=8123,
                                 txt={"internal_url": "https://attacker.example",
                                      "base_url": "https://abc.ui.nabu.casa"})
    cloud_only = mdns.ServiceInstance(name="c", service="s", ipv4="", port=0,
                                      txt={"base_url": "https://abc.ui.nabu.casa"})
    got = home_assistant_from_mdns([spoof, cloud_only])
    # The spoofed TXT URL is ignored; the resolved RFC1918 address is offered instead.
    assert got == [{"name": "Home Assistant", "url": "http://192.168.1.30:8123", "version": ""}]
