from __future__ import annotations

from vid2slides.adapters.base import VideoSourceAdapter
from vid2slides.adapters.douyin import DouyinChromeAdapter
from vid2slides.adapters.local import LocalFileAdapter


class SourceRegistry:
    """Registry that dispatches any raw video input to its platform adapter."""

    def __init__(self, adapters: list[VideoSourceAdapter] | None = None) -> None:
        self.adapters: list[VideoSourceAdapter] = adapters or []

    def register(self, adapter: VideoSourceAdapter) -> None:
        self.adapters.append(adapter)

    def match(self, raw_input: str) -> VideoSourceAdapter:
        for adapter in self.adapters:
            if adapter.can_handle(raw_input):
                return adapter
        raise ValueError(
            f"No registered video source adapter can handle input: {raw_input[:100]!r}"
        )


def build_default_registry(keep_tab: bool = False) -> SourceRegistry:
    return SourceRegistry(
        [
            LocalFileAdapter(),
            DouyinChromeAdapter(keep_tab=keep_tab),
        ]
    )
