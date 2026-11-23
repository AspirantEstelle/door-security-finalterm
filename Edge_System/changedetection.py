"""Class appearance tracking from ch08. An ROI transition is evaluated separately."""
class ChangeDetection:
    def __init__(self):
        self.previous = set()

    def add(self, detections):
        current = {box.label for box in detections}
        appeared = current - self.previous
        self.previous = current
        return sorted(appeared)

    def reset(self):
        self.previous.clear()
