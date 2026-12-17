"""扫 PE 文件的导入表，看谁依赖 torch_cuda.dll / torch_cpu.dll。
用法: python probe_pe_imports.py <目录>
"""
import os
import struct
import sys


def imports_of(path):
    with open(path, 'rb') as f:
        data = f.read()
    if data[:2] != b'MZ':
        return None
    e_lfanew = struct.unpack_from('<I', data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b'PE\0\0':
        return None
    coff = e_lfanew + 4
    nsec = struct.unpack_from('<H', data, coff + 2)[0]
    opt_size = struct.unpack_from('<H', data, coff + 16)[0]
    opt = coff + 20
    magic = struct.unpack_from('<H', data, opt)[0]
    if magic == 0x20b:
        dd = opt + 112
    else:
        dd = opt + 96
    dirs = []
    for i in range(16):
        dirs.append(struct.unpack_from('<II', data, dd + i * 8))
    sec_off = opt + opt_size
    secs = []
    for i in range(nsec):
        o = sec_off + i * 40
        va = struct.unpack_from('<I', data, o + 12)[0]
        vsz = struct.unpack_from('<I', data, o + 8)[0]
        raw = struct.unpack_from('<I', data, o + 20)[0]
        rsz = struct.unpack_from('<I', data, o + 16)[0]
        secs.append((va, vsz, raw, rsz))

    def r2o(rva):
        for va, vsz, raw, rsz in secs:
            if va <= rva < va + max(vsz, rsz):
                return raw + (rva - va)
        return None

    imp_rva, imp_sz = dirs[1]
    if not imp_rva:
        return []
    out = []
    off = r2o(imp_rva)
    if off is None:
        return []
    while True:
        ilt, ts, fc, name_rva, iat = struct.unpack_from('<IIIII', data, off)
        if not name_rva:
            break
        no = r2o(name_rva)
        if no is None:
            break
        end = data.index(b'\0', no)
        out.append(data[no:end].decode('ascii', 'replace'))
        off += 20
    return out


def main():
    root = sys.argv[1]
    targets = [t.lower() for t in sys.argv[2:]] or ['torch_cuda.dll', 'torch_cpu.dll']
    rows = []
    for dirpath, _, files in os.walk(root):
        for fn in files:
            if not fn.lower().endswith(('.dll', '.exe', '.pyd')):
                continue
            p = os.path.join(dirpath, fn)
            try:
                imps = imports_of(p)
            except Exception:
                imps = None
            if not imps:
                continue
            hit = [i for i in imps if i.lower() in targets]
            if hit:
                rows.append((fn, hit))
    if not rows:
        print('没有任何文件导入 %s' % targets)
    for fn, hit in rows:
        print('%-40s -> %s' % (fn, ', '.join(hit)))


if __name__ == '__main__':
    main()
