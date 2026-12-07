"""Wire-size guard shared by request construction and budget reservation.

Matches httpx's JSON body encoding used by the OpenAI client. UTF-8 bytes
remain a conservative token upper bound; no cache discount is assumed.
"""
import json

# 20 unchanged function schemas consume ~22KB. Reserve room for five
# full 500-character choices plus family context; admission uses this same cap.
MAX_REQUEST_BYTES = 32000


def request_bytes(request):
    return json.dumps(request, ensure_ascii=False, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')
