import os
import hashlib
import threading
import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo

# =====================================================================
# INICIALIZAÇÃO DA GPU VIA OPENCL (NVIDIA / INTEL ARC / AMD RADEON)
# =====================================================================
# AI SLOP LFMAOOOOO
_GPU_LOCK = threading.Lock()
_CL_CTX = None
_CL_QUEUE = None
_CL_KERNEL = None
_NOME_MOTOR = "CPU (NumPy Vetorizado)"
_USA_GPU = False
_FORCE_CPU = False

_OPENCL_SRC = r"""
__kernel void caos_v2_transform(
    __global const uchar *in_buf,
    __global uchar *out_buf,
    const uint N,
    const uint canais,
    const uint m,
    const ulong half_mask,
    const ulong k0,
    const ulong k1,
    const ulong k2,
    const ulong k3,
    const int modo_encrypt
) {
    uint i = get_global_id(0);
    if (i >= N) return;

    // 1. Permutacao Feistel Cycle-Walking em [0, N-1] (bijectiva e 100% reversivel)
    ulong x = (ulong)i;
    ulong rks[4];
    rks[0] = k0;
    rks[1] = k1;
    rks[2] = k2;
    rks[3] = k3;

    do {
        ulong L = (x >> m) & half_mask;
        ulong R = x & half_mask;
        for (int r = 0; r < 4; r++) {
            ulong f = (R ^ rks[r]) * 0x9E3779B97F4A7C15UL;
            f ^= (f >> 29);
            f *= 0xBF58476D1CE4E5B9UL;
            f ^= (f >> 31);
            ulong next_R = L ^ (f & half_mask);
            L = R;
            R = next_R;
        }
        x = (L << m) | R;
    } while (x >= (ulong)N);

    uint dest = (uint)x;

    // 2. Difusao caotica em inteiros de 64 bits (identica a CPU)
    ulong z = ((ulong)i ^ k0) + 0x9E3779B97F4A7C15UL;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9UL;
    z ^= k1;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBUL;
    z ^= (z >> 31) ^ k2;
    ulong z2 = (z ^ k3) * (z | 1UL);
    z ^= (z2 >> 17) ^ (z2 << 13);

    uint src_idx = (modo_encrypt ? i : dest) * canais;
    uint dst_idx = (modo_encrypt ? dest : i) * canais;

    for (uint c = 0; c < canais; c++) {
        uchar mask_byte = (uchar)((z >> (16 + c * 8)) & 0xFFUL);
        out_buf[dst_idx + c] = in_buf[src_idx + c] ^ mask_byte;
    }
}
"""


def _inicializar_gpu():
    global _CL_CTX, _CL_QUEUE, _CL_KERNEL, _NOME_MOTOR, _USA_GPU
    try:
        import pyopencl as cl

        gpus = []
        for plat in cl.get_platforms():
            try:
                devs = plat.get_devices(device_type=cl.device_type.GPU)
                gpus.extend(devs)
            except Exception:
                pass

        if not gpus:
            return

        def _gpu_score(dev):
            name = dev.name.lower()
            is_igpu = any(k in name for k in ("uhd", "iris", "hd graphics", "radeon(tm) graphics"))
            is_dgpu = any(k in name for k in ("nvidia", "geforce", "rtx", "gtx", "quadro", "radeon rx", "rx ", "arc"))
            if is_dgpu and not is_igpu:
                return 2
            if not is_igpu:
                return 1
            return 0

        selected = max(gpus, key=_gpu_score)

        _CL_CTX = cl.Context([selected])
        _CL_QUEUE = cl.CommandQueue(_CL_CTX)
        prg = cl.Program(_CL_CTX, _OPENCL_SRC).build()
        _CL_KERNEL = prg.caos_v2_transform
        _NOME_MOTOR = f"GPU ({selected.name.strip()})"
        _USA_GPU = True
    except Exception:
        _USA_GPU = False
        _NOME_MOTOR = "CPU (NumPy Vetorizado)"


_inicializar_gpu()


def set_force_cpu(force: bool):
    global _FORCE_CPU
    _FORCE_CPU = bool(force)


def obter_nome_motor() -> str:
    if _FORCE_CPU:
        return "CPU (Forced in Settings)"
    return _NOME_MOTOR


def is_gpu_active() -> bool:
    return _USA_GPU and not _FORCE_CPU


def _derivar_chaves_v2(senha: str, salt: bytes):
    chave = hashlib.pbkdf2_hmac(
        "sha256",
        senha.encode("utf-8"),
        salt,
        100_000,
        dklen=32,
    )
    k0 = int.from_bytes(chave[0:8], "little")
    k1 = int.from_bytes(chave[8:16], "little")
    k2 = int.from_bytes(chave[16:24], "little")
    k3 = int.from_bytes(chave[24:32], "little")
    return k0, k1, k2, k3


def _calcular_param_feistel(n_pixels: int):
    bits = max(2, (n_pixels - 1).bit_length())
    if bits % 2 != 0:
        bits += 1
    m = bits // 2
    half_mask = (1 << m) - 1
    return m, half_mask


def _executar_v2_gpu(arr: np.ndarray, k0: int, k1: int, k2: int, k3: int, encrypt: bool) -> np.ndarray:
    import pyopencl as cl

    altura, largura, canais = arr.shape
    n_pixels = altura * largura
    m, half_mask = _calcular_param_feistel(n_pixels)

    in_flat = np.ascontiguousarray(arr.reshape((-1,)), dtype=np.uint8)
    out_flat = np.empty_like(in_flat)

    with _GPU_LOCK:
        mf = cl.mem_flags
        buf_in = cl.Buffer(_CL_CTX, mf.READ_ONLY | mf.COPY_HOST_PTR, hostbuf=in_flat)
        buf_out = cl.Buffer(_CL_CTX, mf.WRITE_ONLY, out_flat.nbytes)

        _CL_KERNEL.set_args(
            buf_in,
            buf_out,
            np.uint32(n_pixels),
            np.uint32(canais),
            np.uint32(m),
            np.uint64(half_mask),
            np.uint64(k0),
            np.uint64(k1),
            np.uint64(k2),
            np.uint64(k3),
            np.int32(1 if encrypt else 0),
        )

        # Alinha workgroups em multiplos de 256 (ideal para RDNA 3)
        local_sz = 256
        global_sz = ((n_pixels + local_sz - 1) // local_sz) * local_sz
        cl.enqueue_nd_range_kernel(_CL_QUEUE, _CL_KERNEL, (global_sz,), (local_sz,))
        cl.enqueue_copy(_CL_QUEUE, out_flat, buf_out).wait()

        buf_in.release()
        buf_out.release()

    return out_flat.reshape((altura, largura, canais))


def _executar_v2_cpu(arr: np.ndarray, k0: int, k1: int, k2: int, k3: int, encrypt: bool) -> np.ndarray:
    altura, largura, canais = arr.shape
    n_pixels = altura * largura
    m, half_mask = _calcular_param_feistel(n_pixels)

    idx = np.arange(n_pixels, dtype=np.uint64)
    rks = [np.uint64(k0), np.uint64(k1), np.uint64(k2), np.uint64(k3)]
    M1 = np.uint64(0x9E3779B97F4A7C15)
    M2 = np.uint64(0xBF58476D1CE4E5B9)
    M3 = np.uint64(0x94D049BB133111EB)
    hm = np.uint64(half_mask)
    m_u = np.uint64(m)
    s29 = np.uint64(29)
    s31 = np.uint64(31)

    with np.errstate(over="ignore"):
        x = idx.copy()
        ativos = np.arange(n_pixels, dtype=np.intp)

        while ativos.size > 0:
            sub = x[ativos]
            L = (sub >> m_u) & hm
            R = sub & hm
            for rk in rks:
                f = (R ^ rk) * M1
                f ^= (f >> s29)
                f *= M2
                f ^= (f >> s31)
                L, R = R, (L ^ (f & hm))
            sub = (L << m_u) | R
            x[ativos] = sub
            ativos = ativos[sub >= np.uint64(n_pixels)]

        dest = x.astype(np.intp)

        z = (idx ^ rks[0]) + M1
        z = (z ^ (z >> np.uint64(30))) * M2
        z ^= rks[1]
        z = (z ^ (z >> np.uint64(27))) * M3
        z ^= (z >> s31) ^ rks[2]
        z2 = (z ^ rks[3]) * (z | np.uint64(1))
        z ^= (z2 >> np.uint64(17)) ^ (z2 << np.uint64(13))

    plana = arr.reshape((n_pixels, canais))
    out = np.empty_like(plana)
    shifts = np.array([16 + c * 8 for c in range(canais)], dtype=np.uint64)
    mask_bytes = ((z[:, None] >> shifts[None, :]) & np.uint64(0xFF)).astype(np.uint8)

    if encrypt:
        out[dest] = plana ^ mask_bytes
    else:
        out[:] = plana[dest] ^ mask_bytes

    return out.reshape((altura, largura, canais))


def _executar_v2(arr: np.ndarray, k0: int, k1: int, k2: int, k3: int, encrypt: bool) -> np.ndarray:
    if is_gpu_active():
        return _executar_v2_gpu(arr, k0, k1, k2, k3, encrypt)
    return _executar_v2_cpu(arr, k0, k1, k2, k3, encrypt)


# =====================================================================
# RETROCOMPATIBILIDADE COM A V1 (CASO JA TENHA IMAGENS DO PROTOTIPO)
# =====================================================================
def _gerar_caos_v1(senha: str, salt: bytes, altura: int, largura: int, canais: int):
    chave = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt, 100_000, dklen=64)
    semente = int.from_bytes(chave, "big")
    rng = np.random.default_rng(semente)
    tam_linha = largura * canais

    x = rng.uniform(0.05, 0.95, size=tam_linha).astype(np.float64)
    r = rng.uniform(3.97, 3.9999, size=tam_linha).astype(np.float64)
    eps = 0.05

    for _ in range(20):
        fx = r * x * (1.0 - x)
        x = (1.0 - eps) * fx + eps * np.roll(fx, 1)

    mascara = np.empty((altura, tam_linha), dtype=np.uint8)
    vetor_ordem = np.empty((altura, largura), dtype=np.float64)

    for i in range(altura):
        fx = r * x * (1.0 - x)
        x = (1.0 - eps) * fx + eps * np.roll(fx, 1)
        mascara[i] = ((x * 1e9).astype(np.uint64) & 0xFF).astype(np.uint8)
        vetor_ordem[i] = x[:largura]

    mascara = mascara.reshape((altura, largura, canais))
    perm = np.argsort(vetor_ordem.ravel(), kind="stable")
    return perm, mascara


# =====================================================================
# FUNCOES PUBLICAS PRINCIPAIS
# =====================================================================
def criptografar_imagem(caminho_entrada: str, caminho_saida: str, senha: str, callback=None):
    """
    Criptografa usando o motor v2 (GPU/CPU) e salva PNG rapido (compress_level=1).
    callback(porcentagem: int, etapa: str) e opcional para barras de progresso.
    """
    def avisar(pct, msg):
        if callback:
            callback(pct, msg)

    avisar(10, "Lendo imagem...")
    with Image.open(caminho_entrada) as img:
        modo = "RGBA" if "A" in img.getbands() else "RGB"
        arr = np.array(img.convert(modo), dtype=np.uint8)

    avisar(35, "Derivando chave...")
    salt = os.urandom(16)
    k0, k1, k2, k3 = _derivar_chaves_v2(senha, salt)

    avisar(65, f"Processando ({'GPU' if is_gpu_active() else 'CPU'})...")
    cifrada = _executar_v2(arr, k0, k1, k2, k3, encrypt=True)

    avisar(85, "Gravando PNG...")
    meta = PngInfo()
    meta.add_text("CaosV2", "1")
    meta.add_text("CaosSalt", salt.hex())

    img_out = Image.fromarray(cifrada, mode=modo)
    # compress_level=1 e ~10x mais rapido que o padrao e ruído puro nao comprime mesmo
    img_out.save(caminho_saida, format="PNG", pnginfo=meta, compress_level=1)
    avisar(100, "Concluído")


def descriptografar_para_ram(caminho_entrada: str, senha: str) -> Image.Image:
    """Descriptografa para a RAM (suporta imagens v2 e v1 automaticamente)."""
    with Image.open(caminho_entrada) as img:
        salt_hex = img.info.get("CaosSalt")
        eh_v2 = img.info.get("CaosV2") == "1"
        if not salt_hex:
            raise ValueError("Sem metadados do sistema caótico.")

        salt = bytes.fromhex(salt_hex)
        modo = img.mode if img.mode in ("RGB", "RGBA") else "RGB"
        arr = np.array(img.convert(modo), dtype=np.uint8)

    if eh_v2:
        k0, k1, k2, k3 = _derivar_chaves_v2(senha, salt)
        restaurada = _executar_v2(arr, k0, k1, k2, k3, encrypt=False)
        return Image.fromarray(restaurada, mode=modo)

    # Fallback automatico para imagens antigas da v1
    altura, largura, canais = arr.shape
    perm, mascara = _gerar_caos_v1(senha, salt, altura, largura, canais)
    sem_mascara = np.bitwise_xor(arr, mascara)
    plana_cifrada = sem_mascara.reshape((-1, canais))
    plana_restaurada = np.empty_like(plana_cifrada)
    plana_restaurada[perm] = plana_cifrada
    return Image.fromarray(plana_restaurada.reshape((altura, largura, canais)), mode=modo)


# Aliases em ingles para compatibilidade direta com o app.py
get_engine_name = obter_nome_motor
encrypt_image = criptografar_imagem
decrypt_to_ram = descriptografar_para_ram
