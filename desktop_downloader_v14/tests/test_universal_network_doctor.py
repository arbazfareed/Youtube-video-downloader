import universal_network_doctor as doctor


def probes(dns=True, tcp=True, https=True, portal="clear"):
    def dns_probe(host, timeout):
        return dns, "fake DNS"
    def tcp_probe(host, timeout):
        return tcp, "fake TCP"
    def https_probe(url, timeout):
        return https, "fake HTTPS"
    def portal_probe(timeout):
        return {"status": portal, "http_status": 204 if portal == "clear" else 302,
                "redirected": portal == "detected", "latency_ms": 1.0, "detail": ""}
    return dns_probe, tcp_probe, https_probe, portal_probe


def run(dns=True, tcp=True, https=True, portal="clear"):
    a, b, c, d = probes(dns, tcp, https, portal)
    return doctor.run_diagnostics(endpoints=(("Test", "test.invalid", "https://test.invalid/"),),
                                  dns_probe=a, tcp_probe=b, https_probe=c, portal_probe=d)


def test_healthy_path():
    result = run()
    assert result["status"] == "healthy"
    assert result["summary"]["https_passed"] == 1


def test_dns_failure_short_circuits_tcp_and_https():
    result = run(dns=False)
    assert result["status"] == "dns_failure"
    assert result["endpoints"][0]["tcp_detail"] == "Skipped: DNS failed"


def test_tcp_failure_is_distinguished_from_dns():
    assert run(tcp=False)["status"] == "tcp_unreachable"


def test_https_failure_is_distinguished_from_tcp():
    assert run(https=False)["status"] == "https_failure"


def test_captive_portal_takes_priority():
    result = run(portal="detected")
    assert result["status"] == "captive_portal"
    assert "sign-in" in "\n".join(doctor.build_report(result))


def test_partial_connectivity_is_reported():
    result = doctor.run_diagnostics(
        endpoints=(("A", "a.invalid", "https://a.invalid/"), ("B", "b.invalid", "https://b.invalid/")),
        dns_probe=lambda h, t: (True, "ok"),
        tcp_probe=lambda h, t: (True, "ok"),
        https_probe=lambda u, t: (u.startswith("https://a"), "ok"),
        portal_probe=lambda t: {"status": "clear", "detail": ""},
    )
    assert result["status"] == "partial_connectivity"


def test_timeout_is_clamped():
    result = doctor.run_diagnostics(timeout=100, endpoints=(),
                                    portal_probe=lambda t: {"status": "inconclusive", "detail": ""})
    assert result["timeout_seconds"] == 8.0


def test_report_explains_scope():
    report = "\n".join(doctor.build_report(run()))
    assert "No traffic is captured" in report
    assert "not Wi-Fi radio signal strength" in report
