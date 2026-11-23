#!/bin/bash

# Ensure the script is run as root
if [ "$EUID" -ne 0 ]; then
  echo "Error: Please run this script as root." >&2
  exit 1
fi

SERVICE_NAME="com.local.apple_gemma_server"
PLIST_PATH="/Library/LaunchDaemons/${SERVICE_NAME}.plist"
CONFIG_PATH="/Users/python/configs/init.gemma-4-12b.json"
LOG_DIR="/var/log/apple_gemma_server"

# Attempt to resolve the full path of the binary; fallback to /usr/local/bin or /opt/homebrew/bin
BINARY_PATH=$(command -v start-apple_gemma-server)
if [ -z "$BINARY_PATH" ]; then
  # Check common Apple Silicon and standard binary paths
  for dir in /opt/homebrew/bin /usr/local/bin /Users/python/.local/bin; do
    if [ -x "/Users/python/bin/start-apple_gemma-server" ]; then
      BINARY_PATH="/Users/python/bin/start-apple_gemma-server"
      break
    fi
  done
fi

# If still not found, default to the command name and rely on EnvironmentVariables PATH
if [ -z "$BINARY_PATH" ]; then
  BINARY_PATH="start-apple_gemma-server"
  echo "Warning: 'start-apple_gemma-server' not found in current PATH. Using command name directly."
fi

# Create log directory
mkdir -p "$LOG_DIR"

# Write the LaunchDaemon plist
cat <<EOF > "$PLIST_PATH"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${SERVICE_NAME}</string>

    <key>ProgramArguments</key>
    <array>
        <string>${BINARY_PATH}</string>
        <string>-c</string>
        <string>${CONFIG_PATH}</string>
    </array>

    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:/Users/python/.local/bin</string>
    </dict>

    <key>WorkingDirectory</key>
    <string>/Users/python</string>

    <key>RunAtLoad</key>
    <true/>

    <key>KeepAlive</key>
    <true/>

    <key>StandardOutPath</key>
    <string>${LOG_DIR}/stdout.log</string>

    <key>StandardErrorPath</key>
    <string>${LOG_DIR}/stderr.log</string>
</dict>
</plist>
EOF

# Set required ownership and permissions for LaunchDaemons
chown root:wheel "$PLIST_PATH"
chmod 644 "$PLIST_PATH"

# Unload existing service if already loaded, then bootstrap it into the system domain
launchctl bootout system "$PLIST_PATH" 2>/dev/null
launchctl bootstrap system "$PLIST_PATH"
launchctl enable "system/${SERVICE_NAME}"

echo "Service '${SERVICE_NAME}' has been created, enabled, and started."
echo "Logs are available at: ${LOG_DIR}/"
