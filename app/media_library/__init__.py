"""The owner's authorised picture and video library (Phase 3, M5).

Only folders the owner approved are read. Files are opened READ-ONLY to learn their
format, size, dimensions, orientation and (for video) duration and to make a small
preview thumbnail in 小言's own data folder; an original is never moved, renamed,
changed, uploaded or deleted. No face detection or recognition, nothing inferred about
the people in a picture, no generated media, nothing sent anywhere.
"""
