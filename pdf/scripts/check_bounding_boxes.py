from collections import defaultdict
from dataclasses import dataclass
import json
import sys


# Script to check that the `fields.json` file that Claude creates when analyzing PDFs
# does not have overlapping bounding boxes. See forms.md.


@dataclass
class RectAndField:
    rect: list[float]
    rect_type: str
    field: dict


def rects_intersect(r1, r2):
    disjoint_horizontal = r1[0] >= r2[2] or r1[2] <= r2[0]
    disjoint_vertical = r1[1] >= r2[3] or r1[3] <= r2[1]
    return not (disjoint_horizontal or disjoint_vertical)


# Returns a list of messages that are printed to stdout for Claude to read.
def get_bounding_box_messages(fields_json_stream) -> list[str]:
    messages = []
    fields = json.load(fields_json_stream)
    messages.append(f"Read {len(fields['form_fields'])} fields")

    rects_by_page = defaultdict(list)
    has_error = False
    for f in fields["form_fields"]:
        page_boxes = rects_by_page[f["page_number"]]
        page_boxes.append(RectAndField(f["label_bounding_box"], "label", f))
        entry_rect = f["entry_bounding_box"]
        page_boxes.append(RectAndField(entry_rect, "entry", f))
        if "entry_text" in f:
            font_size = f["entry_text"].get("font_size", 14)
            entry_height = entry_rect[3] - entry_rect[1]
            if entry_height < font_size:
                has_error = True
                messages.append(f"FAILURE: entry bounding box height ({entry_height}) for `{f['description']}` is too short for the text content (font size: {font_size}). Increase the box height or decrease the font size.")
                if len(messages) >= 20:
                    messages.append("Aborting further checks; fix bounding boxes and try again")
                    return messages

    # Group by page and sweep sorted x0 intervals: O(N log N + K) instead of O(N^2).
    for page_boxes in rects_by_page.values():
        page_boxes.sort(key=lambda item: item.rect[0])
        n = len(page_boxes)
        for i in range(n):
            ri = page_boxes[i]
            ri_x0, ri_y0, ri_x1, ri_y1 = ri.rect
            for j in range(i + 1, n):
                rj = page_boxes[j]
                rj_x0, rj_y0, rj_x1, rj_y1 = rj.rect
                if rj_x0 >= ri_x1:
                    break
                if ri_x0 < rj_x1 and ri_y0 < rj_y1 and ri_y1 > rj_y0:
                    has_error = True
                    if ri.field is rj.field:
                        messages.append(f"FAILURE: intersection between label and entry bounding boxes for `{ri.field['description']}` ({ri.rect}, {rj.rect})")
                    else:
                        messages.append(f"FAILURE: intersection between {ri.rect_type} bounding box for `{ri.field['description']}` ({ri.rect}) and {rj.rect_type} bounding box for `{rj.field['description']}` ({rj.rect})")
                    if len(messages) >= 20:
                        messages.append("Aborting further checks; fix bounding boxes and try again")
                        return messages

    if not has_error:
        messages.append("SUCCESS: All bounding boxes are valid")
    return messages

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: check_bounding_boxes.py [fields.json]")
        sys.exit(1)
    # Input file should be in the `fields.json` format described in forms.md.
    with open(sys.argv[1]) as f:
        messages = get_bounding_box_messages(f)
    for msg in messages:
        print(msg)
