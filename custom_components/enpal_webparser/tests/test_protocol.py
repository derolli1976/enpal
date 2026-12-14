#
# Tests for Enpal Webparser - SignalR message framing (api/protocol.py)
#
# Malformed frames from the box must not end the read loop of the Blazor
# clients: decode_messages keeps the messages before the broken one.
#
# To run: pytest custom_components/enpal_webparser/tests/test_protocol.py
#

import pytest

from custom_components.enpal_webparser.api.protocol import decode_messages, encode_message


def test_messages_decode_in_order():
    data = encode_message([1, {}, "x"]) + encode_message([6])
    assert decode_messages(data) == [[1, {}, "x"], [6]]


@pytest.mark.parametrize("tail", [
    b"\x80\x80\x80\x80\x80\x80\x01",  # length prefix longer than 5 bytes
    b"\x05\x92\x01",                  # length beyond the end of the frame
    b"\x02\x92\x01",                  # incomplete MessagePack (ValueError)
    b"\x01\xc1",                      # byte that is never valid MessagePack
])
def test_broken_message_keeps_the_ones_before(tail):
    assert decode_messages(encode_message([6]) + tail) == [[6]]
