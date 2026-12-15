# Wake-word models

hgnull does not bundle precompiled binary wake-word model weights in source
control.

To use an on-device openWakeWord model, point `wake_word.openwakeword.model`
in your local config at an absolute path to a compatible `.tflite` model file.
hgnull does not download wake-word models automatically.
