#!/bin/bash
set -e
cd "$(dirname "$0")"
xcrun clang -fobjc-arc -O2 -framework AppKit -framework ApplicationServices WhatsAppReader.m -o whatsapp-reader

xcrun clang -fobjc-arc -O2 -framework Foundation -framework Vision -framework ImageIO -framework CoreGraphics ScreenshotText.m -o screenshot-text
xcrun clang -fobjc-arc -O2 -framework AppKit -framework ApplicationServices WhatsAppSender.m -o whatsapp-sender
