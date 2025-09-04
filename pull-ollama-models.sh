#!/bin/bash

set -e
set -o pipefail

# Expected output from Ollama server
EXPECTED_OUTPUT="Ollama is running"
MAX_RETRIES=10
SLEEP_TIME_SEC=2
# Port used for pulling model only
OLLAMA_TEMP_PORT_NUM="11155"
OLLAMA_LOCALHOST_PORT="127.0.0.1:${OLLAMA_TEMP_PORT_NUM}"

# Ensure MODEL is set (in Dockerfile)
if [[ -z "$MODEL" ]]; then
    echo "ERROR: MODEL variable is not set. Please specify a model to pull."
    exit 1
fi

# Start Ollama server in the background
OLLAMA_HOST=$OLLAMA_LOCALHOST_PORT /bin/ollama serve &
serve_pid=$!

echo "Starting Ollama server (PID: $serve_pid)..."

# Wait for Ollama to be ready
for ((i=1; i<=MAX_RETRIES; i++))
do
    RESPONSE=$(curl -s "http://${OLLAMA_LOCALHOST_PORT}" || echo "")

    if [[ "$RESPONSE" == "$EXPECTED_OUTPUT" ]]
    then
        echo "Ollama is running (attempt $i)"
        break  # Exit loop and continue script execution
    fi

    echo "Attempt $i/$MAX_RETRIES failed. Retrying in $SLEEP_TIME_SEC seconds..."
    sleep $SLEEP_TIME_SEC
done

# Ollama did not start successfully
if [[ "$RESPONSE" != "$EXPECTED_OUTPUT" ]]
then
    echo "Ollama did not start within $((MAX_RETRIES * SLEEP_TIME_SEC)) seconds"
    kill $serve_pid  # Ensure we clean up the background process
    exit 1
fi

# Continue with pulling the model
echo "Pulling model: $MODEL ..."
if OLLAMA_HOST=$OLLAMA_LOCALHOST_PORT /bin/ollama pull "$MODEL"
then
    echo "Successfully pulled model: $MODEL"
else
    echo "Failed to pull model: $MODEL"
    kill $serve_pid
    exit 1
fi

# Shut down the Ollama server
echo "Stopping Ollama server (PID: $serve_pid)..."
kill $serve_pid
wait $serve_pid 2>/dev/null || true  # Ensure graceful shutdown
echo "Ollama pull server shut down successfully."
