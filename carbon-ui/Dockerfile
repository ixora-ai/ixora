# Build stage — always runs on the build host's native platform
# (avoids SWC/WASM issues under QEMU emulation for ppc64le)
FROM --platform=$BUILDPLATFORM node:20-alpine AS builder

WORKDIR /app

# Install pnpm, pinned to the major that wrote pnpm-lock.yaml: a newer major
# can refuse the install.
RUN npm install -g pnpm@9

# Copy package files
COPY package*.json ./
COPY pnpm-lock.yaml* ./

# Install dependencies
RUN pnpm install --frozen-lockfile

# Copy application files (node_modules excluded via .dockerignore)
COPY . .

# Build the application
RUN pnpm run build

# Production stage — runs on the target platform
FROM node:20-alpine AS runner

WORKDIR /app

# Set to production environment
ENV NODE_ENV=production

# Install pnpm, pinned to the major that wrote pnpm-lock.yaml: a newer major
# can refuse the install.
RUN npm install -g pnpm@9

# Copy package files
COPY package*.json ./
COPY pnpm-lock.yaml* ./

# Install only production dependencies
RUN pnpm install --prod --frozen-lockfile

# Copy built files from builder
COPY --from=builder /app/.next ./.next
COPY --from=builder /app/next.config.ts ./
COPY --from=builder /app/public ./public

# Expose the port
EXPOSE 3000

# Start the application (port 3000 default; package.json uses 3001 for local dev)
CMD ["npx", "next", "start"]
