"""Optional one-character Pi/ESP32 serial protocol and GUI test peer."""

def encode_class(class_id: int) -> bytes:
    """0 is unknown/reject; only ASCII digits 0..9 fit on this wire."""
    if type(class_id) is not int or not 0 <= class_id <= 9:
        raise ValueError("byte UART class ID must be an integer from 0 to 9")
    return bytes((ord("0") + class_id,))


def validate_classes(classes) -> None:
    for row in classes:
        encode_class(row["id"])


def class_choices(classes) -> dict[str, int]:
    """The same IDs/labels used by the Pi classifier and ESP32 routing."""
    choices = {"0 — UNKNOWN / reject": 0}
    for row in classes:
        ident = row["id"]
        if type(ident) is int and 1 <= ident <= 9:
            choices[f"{ident} — {row['label']}"] = ident
    return choices


class ByteUARTSimulator:
    """Manual bench peer; owns a serial port exclusively while the GUI is connected.

    It never captures a camera frame and does not drive motors. P -> K,
    C -> the selected class digit; other bytes are ignored.
    """

    def __init__(self, uart, class_id=0):
        self.uart = uart
        self.class_id = class_id
        encode_class(class_id)

    def poll(self) -> bytes:
        received = self.uart.read(64)
        for command in received:
            if command == ord("P"):
                self.uart.write(b"K")
            elif command == ord("C"):
                self.uart.write(encode_class(self.class_id))
        return received

    def send_class(self, class_id: int) -> None:
        self.uart.write(encode_class(class_id))
