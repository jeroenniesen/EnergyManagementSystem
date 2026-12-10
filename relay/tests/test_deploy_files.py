"""The deploy files agree with each other (#500)."""

from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"


def test_quadlet_selects_the_installed_apparmor_profile():
    quadlet = (DEPLOY / "ems-relay.container").read_text()
    profile = (DEPLOY / "ems-relay.apparmor").read_text()
    install = (DEPLOY / "install.sh").read_text()
    assert "PodmanArgs=--security-opt=apparmor=ems-relay\n" in quadlet
    assert "\nprofile ems-relay flags=" in profile
    assert '"$here/ems-relay.apparmor" /etc/apparmor.d/ems-relay' in install
    assert "apparmor_parser -r -W /etc/apparmor.d/ems-relay" in install


def test_profile_allows_signals_inside_the_container_only():
    rules = [line.strip() for line in (DEPLOY / "ems-relay.apparmor").read_text().splitlines()]
    signals = [r for r in rules if r.startswith("signal")]
    assert signals == ["signal (receive) peer=unconfined,",
                       "signal (send,receive) peer=ems-relay,",
                       "signal (send,receive) peer=crun,"]
    assert "deny mount," in rules


def test_frp_is_gone_from_the_deployment():
    quadlet = (DEPLOY / "ems-relay.container").read_text()
    assert "7000" not in quadlet and "Secret=" not in quadlet
    assert "PublishPort=443:8443\n" in quadlet
    bicep = (DEPLOY.parent / "infra" / "main.bicep").read_text()
    assert "7000" not in bicep
