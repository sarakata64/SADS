---
name: media-forensics
description: How to build detection of AI-generated or manipulated images, video and audio that stays honest about its limits.
---

# media-forensics

Applies when the task touches detection of AI-generated, synthetic or manipulated images, video or audio. Otherwise ignore this skill.

- Detectors sit behind one plug-in interface: each declares its name, version, supported media and inputs, and returns scores with an explanation. Adding or replacing a detector changes nothing else.
- Each analysis records the model, its version, the hash of its weights, the date, the parameters, the preprocessing, the result and the known limits.
- Prefer open-source models whose licence allows the project's use; record the licence and the source of the weights, and check downloaded weights against a published checksum.
- Results are probabilities: report them per detector with their confidence and uncertainty. Never merge them into one "authenticity score" that could mislead, and never conclude that a media file is real because no anomaly was found.
- Measure each detector on labelled data kept apart from any training data: precision, recall and false-positive rate, per category; record dataset versions and re-measure whenever a model changes.
- Analysis works on copies and never alters the original; note that recompression and resizing affect detection.
- Video: sample frames deterministically and check temporal consistency; analyse audio only when enabled.
- Heavy inference runs in workers with timeouts and resource limits, on GPU when available and CPU otherwise.
- Tests use small fixture files and stub detectors for the pipeline logic; tests of real models are marked and run separately.
- Faces are biometric data: also follow the gdpr-privacy skill.
