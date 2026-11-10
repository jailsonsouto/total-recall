#!/usr/bin/env bash
# ==============================================================================
# backup_otimizado.sh — Backup compactado e otimizado do repositório BASECAMP-MCP-INTEGRACAO
# ==============================================================================
# Salva diretamente no Google Drive (My Drive/Projetos-AI)
# ==============================================================================

set -euo pipefail

GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'
BOLD='\033[1m'

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    echo -e "${BOLD}Uso:${NC} $(basename "$0") [DIRETORIO_DESTINO]"
    echo ""
    echo "Gera um backup .zip otimizado de BASECAMP-MCP-INTEGRACAO e valida a integridade com unzip -t."
    exit 0
fi

SOURCE="${BASH_SOURCE[0]}"
while [ -h "$SOURCE" ]; do
  DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
  SOURCE="$(readlink "$SOURCE")"
  [[ $SOURCE != /* ]] && SOURCE="$DIR/$SOURCE"
done
SCRIPT_DIR="$(cd -P "$(dirname "$SOURCE")" && pwd)"
PROJECT_ROOT="$(cd -P "${SCRIPT_DIR}/.." && pwd)"
PROJECT_NAME="$(basename "${PROJECT_ROOT}")"
PARENT_DIR="$(cd -P "${PROJECT_ROOT}/.." && pwd)"

DEFAULT_GDRIVE_DEST="/Users/criacao/Library/CloudStorage/GoogleDrive-jailsouto@gmail.com/My Drive/Projetos-AI"
DEST_DIR="${1:-$DEFAULT_GDRIVE_DEST}"

TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
ZIP_NAME="backup_${PROJECT_NAME}_${TIMESTAMP}.zip"
TMP_DIR="$(mktemp -d -t bc_mcp_backup_XXXXXX)"
TMP_ZIP="${TMP_DIR}/${ZIP_NAME}"

echo -e "${BOLD}${CYAN}📦 [Backup Otimizado] ${PROJECT_NAME}${NC}"
echo -e "  • Origem:      ${PROJECT_ROOT}"
echo -e "  • Destino:     ${DEST_DIR}"
echo -e "  • Arquivo:     ${ZIP_NAME}"
echo ""

echo -e "${YELLOW}⏳ Compactando arquivos e aplicando regras de exclusão...${NC}"
cd "${PARENT_DIR}"

zip -r -q "${TMP_ZIP}" "${PROJECT_NAME}" \
  -x "*/.venv/*" \
  -x "*/venv/*" \
  -x "*/env/*" \
  -x "*/__pycache__/*" \
  -x "*/.pytest_cache/*" \
  -x "*/node_modules/*" \
  -x "*.pyc" \
  -x "*.pyo" \
  -x "*.DS_Store" \
  -x "*/.DS_Store" \
  -x "*.sync.ffs_db" \
  -x "*/.sync.ffs_db"

echo -e "${YELLOW}🔍 Testando integridade do arquivo compactado (unzip -t)...${NC}"
if unzip -t -q "${TMP_ZIP}"; then
    echo -e "${GREEN}✓ Integridade verificada com sucesso (zero erros).${NC}"
else
    echo -e "${RED}✗ Falha na verificação de integridade do ZIP! Abortando cópia.${NC}"
    rm -rf "${TMP_DIR}"
    exit 1
fi

if [ ! -d "${DEST_DIR}" ]; then
    echo -e "${YELLOW}⚠️ Pasta de destino não encontrada: ${DEST_DIR}${NC}"
    mkdir -p "${DEST_DIR}"
fi

FINAL_PATH="${DEST_DIR}/${ZIP_NAME}"
echo -e "${YELLOW}🚀 Gravando no destino final no Google Drive...${NC}"
mv -f "${TMP_ZIP}" "${FINAL_PATH}"
rm -rf "${TMP_DIR}"

FILE_SIZE=$(ls -lh "${FINAL_PATH}" | awk '{print $5}')
echo ""
echo -e "${BOLD}${GREEN}✅ Backup concluído com sucesso!${NC}"
echo -e "  • Arquivo: ${BOLD}${FINAL_PATH}${NC}"
echo -e "  • Tamanho: ${BOLD}${FILE_SIZE}${NC}"
