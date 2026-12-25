"""Gemini engine slots stay stable for existing settings and translation caches."""

MODELS = {1: "gemini-3.6-flash", 3: "gemini-3.5-flash-lite"}
LABELS = {1: "Gemini 3.6 Flash", 3: "Gemini 3.5 Flash-Lite"}
LEGACY = {"gemini-2.5-flash": 1, "gemini-2.5-flash-lite": 3}


def migrate_settings(store):
    # Current builds store a numeric engine index. Older string IDs need conversion.
    ids = {**LEGACY, **{model: index for index, model in MODELS.items()}}
    changes = {}
    for name in store.allKeys():
        field = name.rsplit("/", 1)[-1]
        if field not in (
            "engine",
            "model",
            "model_id",
            "gemini_model",
            "gemini_model_id",
        ):
            continue
        value = store.value(name)
        if not isinstance(value, str):
            continue
        model = value.strip().removeprefix("models/")
        if field == "engine" and model in ids:
            changes[name] = ids[model]
        elif model in LEGACY:
            changes[name] = MODELS[LEGACY[model]]
    for name, value in changes.items():
        store.setValue(name, value)
    if changes:
        store.sync()


def connection_error(exc):
    """Only report known diagnostics. Response text can include credentials."""
    import requests

    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        response = exc.response
        code = response.status_code
        try:
            error = response.json().get("error", {})
            reasons = {
                entry.get("reason")
                for entry in error.get("details", [])
                if isinstance(entry, dict)
            }
            message = str(error.get("message", "")).lower()
        except (ValueError, AttributeError, TypeError):
            reasons, message = set(), ""
        if reasons & {"API_KEY_INVALID", "API_KEY_EXPIRED"} or any(
            marker in message
            for marker in ("api key not valid", "invalid api key", "api key expired")
        ):
            reason = "مفتاح غير صالح"
        elif any(
            str(r).startswith("API_KEY_") and str(r).endswith("_BLOCKED")
            for r in reasons
        ):
            reason = "قيود المفتاح تمنع هذا الطلب"
        else:
            reason = {
                400: "طلب غير صالح",
                401: "مفتاح غير صالح",
                403: "لا توجد صلاحية للوصول",
                404: "النموذج غير متاح",
                408: "انتهت مهلة الطلب",
                429: "تجاوز الحد المؤقت",
                500: "خطأ داخلي في الخادم",
                502: "خطأ في بوابة الخدمة",
                503: "الخدمة غير متاحة مؤقتًا",
                504: "انتهت مهلة الخادم",
            }.get(code, "رفضت الخدمة الطلب" if code < 500 else "خطأ في الخادم")
        return f"{code} {reason}"
    if isinstance(exc, requests.Timeout):
        return "انتهت مهلة الاتصال بالخدمة"
    if isinstance(exc, requests.ConnectionError):
        return "تعذّر الاتصال بالخدمة. تحقّق من الشبكة."
    if isinstance(exc, ValueError) and exc.args == ("key",):
        return "أدخل مفتاح واجهة البرمجة أولًا"
    return "تعذّرت قراءة استجابة الخدمة"
