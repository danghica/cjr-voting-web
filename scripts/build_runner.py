"""Compile the generated voting core with a bounded stdin/stdout adapter."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = r'''
foreign func getchar(): Int32
func number(): Int64 {
    var ch = unsafe { getchar() }
    while (ch == 32 || ch == 10 || ch == 13 || ch == 9) { ch = unsafe { getchar() } }
    var sign: Int64 = 1
    if (ch == 45) { sign = -1; ch = unsafe { getchar() } }
    var value: Int64 = 0
    while (ch >= 48 && ch <= 57) {
        value = value * 10 + Int64(ch - 48)
        ch = unsafe { getchar() }
    }
    return value * sign
}
main(): Int64 {
    let n = number()
    let m = number()
    let width = number()
    let limit = number()
    if (n < 0 || n > 20 || m < 0 || m > 10000 || width < 0 || width > n || limit < 0 || limit > n) { return 2 }
    let cells = if (m * width > 0) { m * width } else { 1 }
    let matrix = unsafe { CPointer<Int64>(calloc(UIntNative(cells), UIntNative(8))) }
    var i: Int64 = 0
    while (i < m * width) {
        unsafe { (matrix + i).write(number()) }
        i = i + 1
    }
    var choices = rankedChoices(n, m, width, matrix, limit)
    unsafe { free(CPointer<Unit>(matrix)) }
    while (choices.nonempty) {
        print(choices.value)
        print(" ")
        choices = choices.next
    }
    println("")
    return 0
}
'''

def build():
    target = ROOT / 'build'
    target.mkdir(exist_ok=True)
    source = target / 'runner.cj'
    source.write_text((ROOT / 'ranked_choice.cj').read_text().split('main():', 1)[0] + ADAPTER)
    with tempfile.TemporaryDirectory(prefix='voting-sdk-') as tmp:
        if os.uname().sysname == 'Darwin':
            spec = importlib.util.spec_from_file_location('native', ROOT / 'scripts/cangjie_toolchain.py')
            native = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(native)
            compiler, env = native.toolchain(Path(tmp))
        else:
            compiler = os.environ.get('CJC') or shutil.which('cjc')
            env = os.environ.copy()
            if not compiler:
                raise RuntimeError('Cangjie 1.0.5 compiler required; set CJC')
            if '1.0.5' not in subprocess.check_output([compiler, '--version'], env=env, text=True):
                raise RuntimeError('Cangjie 1.0.5 required')
        subprocess.run([str(compiler), str(source), '-o', str(target / 'ranked-choice')], env=env, check=True)
        result = subprocess.run([str(target / 'ranked-choice')], input='3 7 2 3\n0 -1 0 -1 0 -1 1 -1 1 -1 2 1 2 1\n', text=True, capture_output=True, env=env, check=True)
        assert result.stdout.split() == ['1','0','2'], result
    print('Built and smoke-tested native runner')

if __name__ == '__main__':
    build()
