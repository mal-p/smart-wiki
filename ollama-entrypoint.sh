#!/bin/bash

# Start Ollama in the foreground (on the correct port) so container keeps running.
export OLLAMA_HOST=0.0.0.0:11434
exec /bin/ollama serve
