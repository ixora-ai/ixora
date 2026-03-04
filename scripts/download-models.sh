#!/bin/bash
# Download embedding models for offline use
# This script downloads the sentence-transformers model to artifacts/models/

set -e

# Configuration
MODEL_NAME="sentence-transformers/all-MiniLM-L6-v2"
MODEL_DIR="artifacts/models/all-MiniLM-L6-v2"

echo "=========================================="
echo "Embedding Model Download Script"
echo "=========================================="
echo ""
echo "Model: $MODEL_NAME"
echo "Target directory: $MODEL_DIR"
echo ""

# Check if Python is available
if ! command -v python3 &> /dev/null; then
    echo "ERROR: Python 3 is required but not found"
    exit 1
fi

# Check if model directory already exists
if [ -d "$MODEL_DIR" ] && [ "$(ls -A $MODEL_DIR)" ]; then
    echo "WARNING: Model directory already exists and is not empty"
    read -p "Do you want to re-download? (y/N): " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        echo "Skipping download"
        exit 0
    fi
    echo "Removing existing model..."
    rm -rf "$MODEL_DIR"
fi

# Create model directory
echo "Creating model directory..."
mkdir -p "$MODEL_DIR"

# Create temporary Python script to download model
echo "Downloading model using sentence-transformers..."
cat > /tmp/download_model.py << 'EOF'
import sys
from sentence_transformers import SentenceTransformer

model_name = sys.argv[1]
output_dir = sys.argv[2]

print(f"Downloading {model_name}...")
model = SentenceTransformer(model_name)

print(f"Saving to {output_dir}...")
model.save(output_dir)

print("Download complete!")
print(f"Model dimension: {model.get_sentence_embedding_dimension()}")
print(f"Max sequence length: {model.max_seq_length}")
EOF

# Install sentence-transformers if not available
if ! python3 -c "import sentence_transformers" 2>/dev/null; then
    echo "Installing sentence-transformers..."
    pip3 install sentence-transformers torch --quiet
fi

# Download model
python3 /tmp/download_model.py "$MODEL_NAME" "$MODEL_DIR"

# Clean up
rm /tmp/download_model.py

# Verify download
echo ""
echo "Verifying download..."
if [ -f "$MODEL_DIR/config.json" ]; then
    echo "✓ config.json found"
else
    echo "✗ config.json missing"
    exit 1
fi

if [ -f "$MODEL_DIR/pytorch_model.bin" ] || [ -f "$MODEL_DIR/model.safetensors" ]; then
    echo "✓ Model weights found"
else
    echo "✗ Model weights missing"
    exit 1
fi

# Calculate directory size
MODEL_SIZE=$(du -sh "$MODEL_DIR" | cut -f1)
echo ""
echo "=========================================="
echo "Download Complete!"
echo "=========================================="
echo "Model location: $MODEL_DIR"
echo "Model size: $MODEL_SIZE"
echo ""
echo "The model is now ready for offline use."
echo "No internet connection will be required at runtime."


