<?php
header('Content-Type: application/json; charset=utf-8');
date_default_timezone_set('Asia/Jakarta');
set_time_limit(0);

$baseDir = __DIR__;
$dataDir = $baseDir . DIRECTORY_SEPARATOR . 'data';
$reportsDir = $dataDir . DIRECTORY_SEPARATOR . 'reports';
$branchesFile = $dataDir . DIRECTORY_SEPARATOR . 'branches.json';
$syncScript = $baseDir . DIRECTORY_SEPARATOR . 'sync_esb.py';

$action = $_GET['action'] ?? '';

function getPythonBinary() {
    $envPy = getenv('PYTHON_BIN');
    if ($envPy && file_exists($envPy)) {
        return $envPy;
    }
    $customCfg = __DIR__ . DIRECTORY_SEPARATOR . 'config.json';
    if (file_exists($customCfg)) {
        $cfg = @json_decode(@file_get_contents($customCfg), true);
        if (!empty($cfg['python_bin']) && file_exists($cfg['python_bin'])) {
            return $cfg['python_bin'];
        }
    }
    if (stripos(PHP_OS, 'WIN') === 0) {
        if (file_exists('C:\\Python314\\python.exe')) {
            return 'C:\\Python314\\python.exe';
        }
        return 'python';
    }
    foreach (['/usr/local/bin/python3', '/usr/bin/python3', '/opt/alt/python311/bin/python3', '/opt/alt/python310/bin/python3', '/opt/alt/python39/bin/python3'] as $cand) {
        if (@is_executable($cand)) {
            return $cand;
        }
    }
    return 'python3';
}

function ensureProtectedDir(string $dirPath) {
    if (!is_dir($dirPath)) {
        @mkdir($dirPath, 0775, true);
    }
    $ht = $dirPath . DIRECTORY_SEPARATOR . '.htaccess';
    if (!file_exists($ht)) {
        @file_put_contents($ht, "<IfModule mod_authz_core.c>\n  Require all denied\n</IfModule>\n<IfModule !mod_authz_core.c>\n  Order allow,deny\n  Deny from all\n</IfModule>\n");
    }
}

function spawnPythonBackground(array $argList, string $errLogPath) {
    $pyBin = getPythonBinary();
    $outLogPath = $errLogPath . '.out';
    if (stripos(PHP_OS, 'WIN') === 0) {
        // Gunakan UTF-16LE Base64 -EncodedCommand agar bebas 100% dari masalah spasi folder ("BS Cabang") & quote stripping PHP Windows
        $psArgs = implode(', ', array_map(function ($a) {
            $winQuoted = '"' . str_replace('"', '\"', (string)$a) . '"';
            return "'" . str_replace("'", "''", $winQuoted) . "'";
        }, $argList));
        $psPy = "'" . str_replace("'", "''", $pyBin) . "'";
        $psErr = "'" . str_replace("'", "''", $errLogPath) . "'";
        $psOut = "'" . str_replace("'", "''", $outLogPath) . "'";
        $psScript = "Start-Process -WindowStyle Hidden -FilePath {$psPy} -ArgumentList @({$psArgs}) -RedirectStandardError {$psErr} -RedirectStandardOutput {$psOut}";
        $b64 = base64_encode(iconv('UTF-8', 'UTF-16LE', $psScript));
        exec("powershell -NoProfile -NonInteractive -EncodedCommand {$b64} 2>NUL", $o, $ret);
        return $ret === 0;
    }
    $escaped = implode(' ', array_map('escapeshellarg', $argList));
    $cmd = 'nohup ' . escapeshellarg($pyBin) . ' ' . $escaped
         . ' > ' . escapeshellarg($outLogPath)
         . ' 2> ' . escapeshellarg($errLogPath)
         . ' < /dev/null &';
    exec($cmd);
    return true;
}

function jsonOut($data, $code = 200) {
    http_response_code($code);
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT);
    exit;
}

if ($action === 'branches') {
    if (!file_exists($branchesFile)) {
        $cmd = escapeshellarg(getPythonBinary()) . ' ' . escapeshellarg($syncScript) . ' --branches-only 2>&1';
        exec($cmd, $out, $ret);
        if ($ret !== 0 || !file_exists($branchesFile)) {
            jsonOut(['ok' => false, 'error' => 'Gagal memuat daftar cabang', 'detail' => implode("\n", $out)], 500);
        }
    }
    $branches = json_decode(file_get_contents($branchesFile), true);
    jsonOut(['ok' => true, 'branches' => $branches]);
}

if ($action === 'list_reports') {
    $list = [];
    if (is_dir($reportsDir)) {
        foreach (glob($reportsDir . DIRECTORY_SEPARATOR . '*.json') as $f) {
            $base = basename($f, '.json');
            $parts = explode('_', $base, 2);
            if (count($parts) === 2) {
                $rep = @json_decode(@file_get_contents($f), true);
                $meta = $rep['meta'] ?? [];
                $sum = $rep['summary'] ?? [];
                $list[] = [
                    'branchCode' => $parts[0],
                    'branchName' => $meta['branchName'] ?? $parts[0],
                    'outletLocation' => $meta['outletLocation'] ?? '-',
                    'month' => $parts[1],
                    'startDate' => $meta['startDate'] ?? ($parts[1] . '-01'),
                    'endDate' => $meta['endDate'] ?? '',
                    'daysCount' => $meta['daysCount'] ?? 0,
                    'qtyIn' => $sum['qtyIn'] ?? 0,
                    'qtySold' => $sum['qtySold'] ?? 0,
                    'qtyBS' => $sum['qtyBS'] ?? 0,
                    'bsRatioInPct' => $sum['bsRatioInPct'] ?? 0,
                    'updatedAt' => date('Y-m-d H:i:s', filemtime($f))
                ];
            }
        }
    }
    jsonOut(['ok' => true, 'reports' => $list]);
}

if ($action === 'trend') {
    $branch = preg_replace('/[^A-Za-z0-9_-]/', '', $_GET['branch'] ?? 'SAIA');
    $points = [];
    if (is_dir($reportsDir)) {
        $files = glob($reportsDir . DIRECTORY_SEPARATOR . "{$branch}_*.json") ?: [];
        sort($files);
        foreach ($files as $f) {
            $rep = json_decode(file_get_contents($f), true);
            if (!$rep || empty($rep['meta']['month'])) {
                continue;
            }
            $m = $rep['meta'];
            $s = $rep['summary'] ?? [];
            $cats = [];
            foreach (($rep['byCategory'] ?? []) as $c) {
                $cats[] = [
                    'category' => $c['category'] ?? 'Lainnya',
                    'qtyIn' => $c['qtyIn'] ?? 0,
                    'qtySold' => $c['qtySold'] ?? 0,
                    'qtyBS' => $c['qtyBS'] ?? 0,
                    'bsRatioInPct' => $c['bsRatioInPct'] ?? null,
                ];
            }
            $subCats = [];
            if (!empty($rep['bySubCategory']) && is_array($rep['bySubCategory'])) {
                foreach ($rep['bySubCategory'] as $sc) {
                    $qIn = $sc['qtyIn'] ?? 0;
                    $qBS = $sc['qtyBS'] ?? 0;
                    $pct = array_key_exists('bsRatioInPct', $sc)
                        ? $sc['bsRatioInPct']
                        : ($qIn > 0 ? round(($qBS / $qIn) * 100, 2) : null);
                    $subCats[] = [
                        'subCategory' => $sc['subCategory'] ?? '-',
                        'category' => $sc['category'] ?? 'Lainnya',
                        'qtyIn' => $qIn,
                        'qtyBS' => $qBS,
                        'bsRatioInPct' => $pct,
                    ];
                }
            } elseif (!empty($rep['byItem']) && is_array($rep['byItem'])) {
                $subMap = [];
                foreach ($rep['byItem'] as $it) {
                    $scName = $it['subCategory'] ?? '-';
                    $catName = $it['category'] ?? 'Lainnya';
                    $key = $catName . '||' . $scName;
                    if (!isset($subMap[$key])) {
                        $subMap[$key] = [
                            'subCategory' => $scName,
                            'category' => $catName,
                            'qtyIn' => 0,
                            'qtyBS' => 0,
                        ];
                    }
                    $subMap[$key]['qtyIn'] += ($it['qtyIn'] ?? 0);
                    $subMap[$key]['qtyBS'] += ($it['qtyBS'] ?? 0);
                }
                foreach ($subMap as $sm) {
                    $sm['bsRatioInPct'] = $sm['qtyIn'] > 0 ? round(($sm['qtyBS'] / $sm['qtyIn']) * 100, 2) : null;
                    $subCats[] = $sm;
                }
            }
            $points[] = [
                'month' => $m['month'],
                'startDate' => $m['startDate'] ?? '',
                'endDate' => $m['endDate'] ?? '',
                'daysCount' => $m['daysCount'] ?? 0,
                'generatedAt' => $m['generatedAt'] ?? date('Y-m-d H:i:s', filemtime($f)),
                'qtyIn' => $s['qtyIn'] ?? 0,
                'qtySold' => $s['qtySold'] ?? 0,
                'qtyBS' => $s['qtyBS'] ?? 0,
                'qtyBalance' => $s['qtyBalance'] ?? (($s['qtyIn'] ?? 0) - ($s['qtySold'] ?? 0) - ($s['qtyBS'] ?? 0)),
                'bsRatioInPct' => $s['bsRatioInPct'] ?? 0,
                'bsRatioOutPct' => $s['bsRatioOutPct'] ?? 0,
                'bsAmount' => $s['bsAmount'] ?? 0,
                'bsCogs' => $s['bsCogs'] ?? 0,
                'salesAmount' => $s['salesAmount'] ?? 0,
                'byCategory' => $cats,
                'bySubCategory' => $subCats,
                'dailyByCategory' => $rep['dailyByCategory'] ?? [],
            ];
        }
    }
    usort($points, fn($a, $b) => strcmp($a['month'], $b['month']));
    jsonOut([
        'ok' => true,
        'branch' => $branch,
        'systemMonth' => date('Y-m'),
        'points' => $points,
    ]);
}

if ($action === 'report') {
    $branch = preg_replace('/[^A-Za-z0-9_-]/', '', $_GET['branch'] ?? 'SAIA');
    $month = preg_replace('/[^0-9-]/', '', $_GET['month'] ?? date('Y-m'));
    $file = $reportsDir . DIRECTORY_SEPARATOR . "{$branch}_{$month}.json";
    if (!file_exists($file)) {
        jsonOut(['ok' => true, 'exists' => false, 'branch' => $branch, 'month' => $month]);
    }
    $report = json_decode(file_get_contents($file), true);
    jsonOut(['ok' => true, 'exists' => true, 'report' => $report]);
}

if ($action === 'export_excel') {
    $branch = preg_replace('/[^A-Za-z0-9_-]/', '', $_GET['branch'] ?? 'SAIA');
    $month = preg_replace('/[^0-9-]/', '', $_GET['month'] ?? date('Y-m'));
    $jsonFile = $reportsDir . DIRECTORY_SEPARATOR . "{$branch}_{$month}.json";
    if (!file_exists($jsonFile)) {
        jsonOut(['ok' => false, 'error' => "Laporan {$branch} ({$month}) belum tersedia"], 404);
    }

    $exportsDir = $dataDir . DIRECTORY_SEPARATOR . 'exports';
    if (!is_dir($exportsDir)) {
        mkdir($exportsDir, 0777, true);
    }
    $outXlsx = $exportsDir . DIRECTORY_SEPARATOR . "Laporan_BS_{$branch}_{$month}.xlsx";
    $excelScript = $baseDir . DIRECTORY_SEPARATOR . 'export_excel_dashboard.py';

    $cmd = escapeshellarg(getPythonBinary()) . ' ' . escapeshellarg($excelScript)
         . ' --branch ' . escapeshellarg($branch)
         . ' --month ' . escapeshellarg($month)
         . ' --out ' . escapeshellarg($outXlsx) . ' 2>&1';
    exec($cmd, $out, $ret);
    if ($ret !== 0 || !file_exists($outXlsx)) {
        jsonOut([
            'ok' => false,
            'error' => 'Gagal membuat file Excel Dashboard',
            'detail' => implode("\n", $out),
        ], 500);
    }

    $dlName = "Laporan_BS_{$branch}_{$month}.xlsx";
    header('Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
    header('Content-Disposition: attachment; filename="' . $dlName . '"');
    header('Content-Length: ' . filesize($outXlsx));
    header('Cache-Control: no-cache, must-revalidate');
    readfile($outXlsx);
    exit;
}

if ($action === 'upload_chunk') {
    $fileId = preg_replace('/[^A-Za-z0-9_-]/', '', $_POST['fileId'] ?? '');
    $chunkIdx = intval($_POST['chunkIndex'] ?? 0);
    $fileName = basename($_POST['fileName'] ?? 'upload.bin');
    if ($fileId === '' || empty($_FILES['chunk']['tmp_name'])) {
        jsonOut(['ok' => false, 'error' => 'Chunk upload tidak valid'], 400);
    }
    $tmpDir = $dataDir . DIRECTORY_SEPARATOR . 'tmp';
    ensureProtectedDir($tmpDir);
    $ext = strtolower(pathinfo($fileName, PATHINFO_EXTENSION));
    $target = $tmpDir . DIRECTORY_SEPARATOR . $fileId . '.' . ($ext ?: 'bin');
    $mode = ($chunkIdx === 0) ? 'wb' : 'ab';
    $outFp = fopen($target, $mode);
    $inFp = fopen($_FILES['chunk']['tmp_name'], 'rb');
    stream_copy_to_stream($inFp, $outFp);
    fclose($inFp);
    fclose($outFp);
    jsonOut(['ok' => true, 'chunkIndex' => $chunkIdx]);
}

if ($action === 'process_uploaded') {
    $input = json_decode(file_get_contents('php://input'), true) ?: [];
    $month = preg_replace('/[^0-9-]/', '', $input['month'] ?? date('Y-m'));
    $branch = preg_replace('/[^A-Za-z0-9_-]/', '', $input['branch'] ?? 'SAIA');
    $filesMeta = $input['files'] ?? [];
    $tmpDir = $dataDir . DIRECTORY_SEPARATOR . 'tmp';
    ensureProtectedDir($tmpDir);
    $paths = [];
    foreach ($filesMeta as $fm) {
        $fid = preg_replace('/[^A-Za-z0-9_-]/', '', $fm['fileId'] ?? '');
        $ext = strtolower(pathinfo($fm['fileName'] ?? '', PATHINFO_EXTENSION));
        $p = $tmpDir . DIRECTORY_SEPARATOR . $fid . '.' . ($ext ?: 'bin');
        if (file_exists($p)) {
            $paths[] = $p;
        }
    }
    if (empty($paths)) {
        jsonOut(['ok' => false, 'error' => 'File upload tidak ditemukan'], 400);
    }

    $jobId = 'job_' . time() . '_' . substr(md5(uniqid('', true)), 0, 6);
    $jobFile = $tmpDir . DIRECTORY_SEPARATOR . $jobId . '.json';
    file_put_contents($jobFile, json_encode([
        'status' => 'running',
        'message' => 'Menyiapkan pemrosesan dokumen ESB di server...'
    ], JSON_UNESCAPED_UNICODE));

    $importScript = $baseDir . DIRECTORY_SEPARATOR . 'import_esb_files.py';
    $argList = array_merge([$importScript, '--month', $month, '--branch', $branch, '--job-file', $jobFile, '--cleanup'], $paths);
    $errLog = $tmpDir . DIRECTORY_SEPARATOR . $jobId . '.err.log';
    spawnPythonBackground($argList, $errLog);

    jsonOut(['ok' => true, 'jobId' => $jobId]);
}

if ($action === 'job_status') {
    $jobId = preg_replace('/[^A-Za-z0-9_-]/', '', $_GET['jobId'] ?? '');
    $tmpDir = $dataDir . DIRECTORY_SEPARATOR . 'tmp';
    $jobFile = $tmpDir . DIRECTORY_SEPARATOR . $jobId . '.json';
    $errLog = $tmpDir . DIRECTORY_SEPARATOR . $jobId . '.err.log';
    $outLog = $errLog . '.out';
    if ($jobId === '' || !file_exists($jobFile)) {
        jsonOut(['ok' => false, 'error' => 'Job tidak ditemukan'], 404);
    }
    $job = json_decode(file_get_contents($jobFile), true) ?: ['status' => 'running', 'message' => 'Memproses...'];

    // Jika proses Python gagal start sebelum sempat menulis status error ke jobFile
    if (($job['status'] ?? '') === 'running' && file_exists($errLog) && filesize($errLog) > 0 && (time() - filemtime($jobFile)) >= 4) {
        $errText = trim((string)@file_get_contents($errLog));
        if ($errText !== '') {
            $lines = array_filter(array_map('trim', explode("\n", $errText)));
            $lastLine = end($lines) ?: $errText;
            $shortErr = function_exists('mb_substr') ? mb_substr($lastLine, 0, 220) : substr($lastLine, 0, 220);
            $job = ['status' => 'error', 'message' => 'Proses terhenti: ' . $shortErr];
        }
    }

    if (in_array($job['status'] ?? '', ['done', 'error'], true)) {
        @unlink($jobFile);
        @unlink($errLog);
        @unlink($outLog);
    }
    jsonOut(['ok' => true, 'job' => $job]);
}

if ($action === 'import_folder') {
    $input = json_decode(file_get_contents('php://input'), true) ?: $_POST;
    $month = preg_replace('/[^0-9-]/', '', $input['month'] ?? $_GET['month'] ?? date('Y-m'));
    $branch = preg_replace('/[^A-Za-z0-9_-]/', '', $input['branch'] ?? $_GET['branch'] ?? 'SAIA');
    $importsDir = $baseDir . DIRECTORY_SEPARATOR . 'imports';
    if (!is_dir($importsDir)) {
        mkdir($importsDir, 0777, true);
    }
    $files = array_merge(
        glob($importsDir . DIRECTORY_SEPARATOR . '*.zip') ?: [],
        glob($importsDir . DIRECTORY_SEPARATOR . '*.xlsx') ?: []
    );
    if (empty($files)) {
        jsonOut(['ok' => false, 'error' => 'Folder imports/ kosong. Taruh file .zip atau .xlsx hasil export ESB di folder imports/'], 400);
    }
    $importScript = $baseDir . DIRECTORY_SEPARATOR . 'import_esb_files.py';
    $cmd = escapeshellarg(getPythonBinary()) . ' ' . escapeshellarg($importScript)
         . ' --month ' . escapeshellarg($month)
         . ' --branch ' . escapeshellarg($branch);
    foreach ($files as $f) {
        $cmd .= ' ' . escapeshellarg($f);
    }
    $cmd .= ' 2>&1';
    exec($cmd, $out, $ret);
    if ($ret !== 0) {
        jsonOut(['ok' => false, 'error' => 'Gagal memproses file di imports/', 'detail' => implode("\n", $out)], 500);
    }
    jsonOut(['ok' => true, 'log' => implode("\n", $out)]);
}

if ($action === 'save_report') {
    $input = json_decode(file_get_contents('php://input'), true);
    if (!$input || empty($input['meta']['branchCode']) || empty($input['meta']['month'])) {
        jsonOut(['ok' => false, 'error' => 'Payload laporan tidak valid'], 400);
    }
    $branch = preg_replace('/[^A-Za-z0-9_-]/', '', $input['meta']['branchCode']);
    $month = preg_replace('/[^0-9-]/', '', $input['meta']['month']);
    if (!is_dir($reportsDir)) {
        mkdir($reportsDir, 0777, true);
    }
    $file = $reportsDir . DIRECTORY_SEPARATOR . "{$branch}_{$month}.json";
    file_put_contents($file, json_encode($input, JSON_UNESCAPED_UNICODE | JSON_PRETTY_PRINT));
    jsonOut(['ok' => true, 'saved' => basename($file)]);
}

if ($action === 'sync_start' || $action === 'sync') {
    $input = json_decode(file_get_contents('php://input'), true) ?: $_POST;
    $branch = strtoupper(trim(preg_replace('/[^A-Za-z0-9_-]/', '', $input['branch'] ?? '')));
    $esbUser = trim((string)($input['username'] ?? ''));
    $esbPass = (string)($input['password'] ?? '');
    $start = preg_replace('/[^0-9-]/', '', $input['start'] ?? '');
    $end = preg_replace('/[^0-9-]/', '', $input['end'] ?? '');
    $force = !empty($input['force']);

    // 1. Wajib pilih 1 cabang spesifik (bukan kosong / ALL)
    if ($branch === '' || $branch === 'ALL') {
        jsonOut(['ok' => false, 'error' => 'Silakan pilih 1 cabang spesifik terlebih dahulu sebelum menarik data API ESB.'], 400);
    }

    // 2. Wajib isi Username & Password ESB masing-masing user
    if ($esbUser === '' || $esbPass === '') {
        jsonOut(['ok' => false, 'error' => 'Silakan masukkan Username dan Password ESB Core Anda terlebih dahulu.'], 400);
    }

    // 3. Pilihan A: Kunci ketat hanya untuk periode bulan berjalan sistem (Tgl 1 bulan ini s/d Hari Ini)
    $curYm = date('Y-m');
    $minDate = $curYm . '-01';
    $maxDate = date('Y-m-d');
    if ($start === '') {
        $start = $minDate;
    }
    if ($end === '') {
        $end = $maxDate;
    }
    if (!preg_match('/^\d{4}-\d{2}-\d{2}$/', $start) || !preg_match('/^\d{4}-\d{2}-\d{2}$/', $end)) {
        jsonOut(['ok' => false, 'error' => 'Format tanggal tidak valid.'], 400);
    }
    if (substr($start, 0, 7) !== $curYm || substr($end, 0, 7) !== $curYm) {
        jsonOut([
            'ok' => false,
            'error' => "Penarikan via API ESB dikunci khusus untuk periode bulan berjalan ({$curYm}). Untuk data bulan sebelumnya silakan gunakan Upload Dokumen Export ESB (.zip/.xlsx)."
        ], 400);
    }
    if ($start > $end) {
        jsonOut(['ok' => false, 'error' => 'Tanggal Mulai tidak boleh melebihi Tanggal Akhir.'], 400);
    }
    if ($end > $maxDate) {
        $end = $maxDate;
    }

    $tmpDir = $dataDir . DIRECTORY_SEPARATOR . 'tmp';
    ensureProtectedDir($tmpDir);

    $jobId = 'job_sync_' . time() . '_' . substr(md5(uniqid('', true)), 0, 6);
    $jobFile = $tmpDir . DIRECTORY_SEPARATOR . $jobId . '.json';
    $credFile = $tmpDir . DIRECTORY_SEPARATOR . 'cred_' . $jobId . '.json';

    file_put_contents($credFile, json_encode([
        'username' => $esbUser,
        'password' => $esbPass,
    ], JSON_UNESCAPED_UNICODE));

    file_put_contents($jobFile, json_encode([
        'status' => 'running',
        'message' => "Menyiapkan koneksi API ESB untuk cabang {$branch}...",
    ], JSON_UNESCAPED_UNICODE));

    $argList = [
        $syncScript,
        '--branch', $branch,
        '--month', $curYm,
        '--start', $start,
        '--end', $end,
        '--cred-file', $credFile,
        '--job-file', $jobFile,
    ];
    if ($force) {
        $argList[] = '--force';
    }

    $errLog = $tmpDir . DIRECTORY_SEPARATOR . $jobId . '.err.log';
    spawnPythonBackground($argList, $errLog);

    jsonOut([
        'ok' => true,
        'jobId' => $jobId,
        'branch' => $branch,
        'month' => $curYm,
    ]);
}

jsonOut(['ok' => false, 'error' => 'Unknown action'], 400);
