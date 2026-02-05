#!/bin/bash
# Browser daemon control script
cd "$(dirname "$0")"

# Load .env if exists
[ -f .env ] && export $(grep -v '^#' .env | xargs)

case "$1" in
    start)
        echo "Starting browser daemon..."
        source venv/bin/activate
        python browser_server.py &
        echo "Browser daemon started"
        ;;
    stop)
        echo "Stopping browser daemon..."
        PID_FILE="$HOME/.browser-agent/browser.pid"
        if [ -f "$PID_FILE" ]; then
            kill $(cat "$PID_FILE") 2>/dev/null
            rm -f "$PID_FILE"
            rm -f "$HOME/.browser-agent/browser.sock"
            echo "Browser daemon stopped"
        else
            echo "No browser daemon running"
        fi
        ;;
    status)
        PID_FILE="$HOME/.browser-agent/browser.pid"
        if [ -f "$PID_FILE" ] && kill -0 $(cat "$PID_FILE") 2>/dev/null; then
            echo "Browser daemon is running (PID: $(cat $PID_FILE))"
        else
            echo "Browser daemon is not running"
        fi
        ;;
    restart)
        $0 stop
        sleep 1
        $0 start
        ;;
    *)
        echo "Usage: $0 {start|stop|status|restart}"
        exit 1
        ;;
esac
