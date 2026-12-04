"""Shared format for settings submitted through the browser dialog."""

DIALOG_SUBMISSION = "intake_dialog"


def require_dialog_submission(intake):
    if not isinstance(intake, dict) or intake.get("submitted_via") != DIALOG_SUBMISSION:
        raise ValueError("请打开本轮构建弹窗，点击「开始构建」后使用它保存的配置。")


def sampling_size(settings):
    value = settings.get("sample_size", 300)
    if value == "all" or (type(value) is int and value in (300, 500)):
        return value
    raise ValueError("资料用量请选择 300 条、500 条或全部数据。")
