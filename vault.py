"""Windows Credential Manager, current user and current computer only."""
import win32cred

TARGET = "YaGPT/YandexIoT"


def save(token):
    win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC,
                             TargetName=TARGET, UserName="YaGPT",
                             CredentialBlob=token,
                             Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)


def load():
    return win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)["CredentialBlob"].decode("utf-16le")


def forget():
    win32cred.CredDelete(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
