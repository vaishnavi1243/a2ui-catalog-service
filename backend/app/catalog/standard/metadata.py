"""Presentation metadata for standard components, keyed by official component name.
Component names/schemas come from the SDK; a component missing here still registers
(category 'other', no examples). Examples are validated against the catalog in tests."""

from app.catalog.models import ComponentExample


def _ex(title: str, component: dict) -> ComponentExample:
    return ComponentExample(title=title, component=component)


METADATA: dict[str, dict] = {
    "Text": {"category": "display", "tags": ["text", "label", "typography"],
             "examples": [_ex("Body text", {"id": "t1", "component": "Text", "text": "Hello", "variant": "body"})]},
    "Image": {"category": "display", "tags": ["image", "media"],
              "examples": [_ex("Image", {"id": "i1", "component": "Image", "url": "https://example.com/a.png"})]},
    "Icon": {"category": "display", "tags": ["icon"],
             "examples": [_ex("Named icon", {"id": "ic1", "component": "Icon", "name": "search"})]},
    "Video": {"category": "media", "tags": ["video", "media"],
              "examples": [_ex("Video", {"id": "v1", "component": "Video", "url": "https://example.com/a.mp4"})]},
    "AudioPlayer": {"category": "media", "tags": ["audio", "media"],
                    "examples": [_ex("Audio", {"id": "a1", "component": "AudioPlayer", "url": "https://example.com/a.mp3"})]},
    "Row": {"category": "layout", "tags": ["layout", "horizontal"],
            "examples": [_ex("Row of two", {"id": "r1", "component": "Row", "children": ["t1", "t2"]})]},
    "Column": {"category": "layout", "tags": ["layout", "vertical"],
               "examples": [_ex("Column of two", {"id": "c1", "component": "Column", "children": ["t1", "t2"]})]},
    "List": {"category": "layout", "tags": ["layout", "list", "scroll"],
             "examples": [_ex("Static list", {"id": "l1", "component": "List", "children": ["t1", "t2"]})]},
    "Card": {"category": "layout", "tags": ["container", "card"],
             "examples": [_ex("Card", {"id": "cd1", "component": "Card", "child": "t1"})]},
    "Tabs": {"category": "layout", "tags": ["navigation", "tabs"],
             "examples": [_ex("Two tabs", {"id": "tb1", "component": "Tabs", "tabs": [{"title": "One", "child": "t1"}, {"title": "Two", "child": "t2"}]})]},
    "Modal": {"category": "layout", "tags": ["overlay", "dialog"],
              "examples": [_ex("Modal", {"id": "m1", "component": "Modal", "trigger": "b1", "content": "t1"})]},
    "Divider": {"category": "layout", "tags": ["separator"],
                "examples": [_ex("Horizontal divider", {"id": "d1", "component": "Divider"})]},
    "Button": {"category": "input", "tags": ["action", "click"],
               "examples": [_ex("Event button", {"id": "b1", "component": "Button", "child": "t1", "action": {"event": {"name": "submit"}}})]},
    "TextField": {"category": "input", "tags": ["form", "text-input"],
                  "examples": [_ex("Text field", {"id": "tf1", "component": "TextField", "label": "Name", "value": {"@path": "/name"}})]},
    "CheckBox": {"category": "input", "tags": ["form", "boolean"],
                 "examples": [_ex("Checkbox", {"id": "cb1", "component": "CheckBox", "label": "Agree", "value": {"@path": "/agree"}})]},
    "ChoicePicker": {"category": "input", "tags": ["form", "select"],
                     "examples": [_ex("Picker", {"id": "cp1", "component": "ChoicePicker", "options": [{"label": "A", "value": "a"}], "value": ["a"]})]},
    "Slider": {"category": "input", "tags": ["form", "range"],
               "examples": [_ex("Slider", {"id": "s1", "component": "Slider", "label": "Volume", "max": 10, "value": {"@path": "/vol"}})]},
    "DateTimeInput": {"category": "input", "tags": ["form", "date", "time"],
                      "examples": [_ex("Date input", {"id": "dt1", "component": "DateTimeInput", "value": {"@path": "/when"}, "enableDate": True})]},
}
