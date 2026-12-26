"""Společné významy stavů pro API a servisní web."""


def probe_label(profile: str, role: str, name: str | None = None) -> str:
    if profile == "sauna":
        return "Sonda 1 · sauna" if role == "chamber" else "Sonda 2 · sauna"
    if name and not name.endswith(" · role nepotvrzená"):
        return name
    return "V udírně" if role == "chamber" else "Venku"


def alarm_label(alarm: dict) -> str:
    if alarm["kind"] == "DEVICE_HEALTH":
        return {
            "undervoltage": "Nízké napětí Raspberry Pi",
            "disk_low": "Dochází místo pro historii",
            "history_not_recorded": "Historie se neukládá",
        }.get(alarm.get("reason"), "Závada Raspberry Pi")
    return alarm["title"]
