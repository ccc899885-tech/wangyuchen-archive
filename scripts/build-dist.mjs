// 生成发布目录 dist/：只包含站点运行必需的文件。
// 目的：site/data 里的 messages.json / live.json / performances.json 是完整存档（十几 MB），
// 网页实际只需要已合并好的 archive.js，打包进发布目录会拖慢加载甚至超出部署体积限制。
// 用法：node scripts/build-dist.mjs
import { mkdirSync, copyFileSync, readFileSync, writeFileSync, rmSync, statSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve, join } from 'node:path';

const __dirname = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(__dirname, '..');
const SITE = join(ROOT, 'site');
const DIST = join(ROOT, 'dist');

rmSync(DIST, { recursive: true, force: true });
mkdirSync(DIST, { recursive: true });

function cp(rel) {
  const src = join(SITE, rel);
  const dst = join(DIST, rel);
  mkdirSync(dirname(dst), { recursive: true });
  copyFileSync(src, dst);
  return statSync(dst).size;
}

// 整目录复制（表情图这类「很多个小文件」的资源，逐个写白名单不现实，也不好维护）
function cpDir(rel) {
  const src = join(SITE, rel);
  const dst = join(DIST, rel);
  let n = 0;
  let bytes = 0;
  const walk = (from, to) => {
    mkdirSync(to, { recursive: true });
    for (const e of readdirSync(from, { withFileTypes: true })) {
      if (e.isDirectory()) walk(join(from, e.name), join(to, e.name));
      else if (e.isFile()) {
        copyFileSync(join(from, e.name), join(to, e.name));
        n += 1;
        bytes += statSync(join(to, e.name)).size;
      }
    }
  };
  walk(src, dst);
  return { n, bytes };
}

const files = [
  'index.html',
  'stats.html', // 翻译使用统计（带密码；主站由 Worker 屏蔽该路径，只有 GitHub Pages 备份站能打开）
  'admin-7f2a.html', // 行程后台（隐藏地址 + 密码；不在站内暴露入口，页面 noindex）
  'wish-admin-7f2a.html', // 寄语审核后台（隐藏地址 + 密码；复用 admin:pass，不在站内暴露入口）
  'stage.html', // 舞台纪念页「在人间凑数的日子」（独立页，单独链接，不挂主页）
  'theater.html', // 沉浸式剧场「在人间凑数的日子」子页面 /theater（独立页，2026-12-16 发布）
  'css/style.css',
  'css/stage.css',
  'css/ticket.css', // 抽票根浮层样式（寄语页单独引，不需要整份 demo.css）
  'js/app.js',
  'js/stage.js',
  'vendor/hls.min.js',
  'vendor/qrcode.js',         // 舞台页二维码（大屏模式扫码写入 / 册子分享面板），UMD 自带，无外链
  'assets/newfan-guide.jpg',
  'assets/gs2024-1.jpg',      // 2024 公式照（微博，蓝格纹礼服）
  'assets/gs2024-2.jpg',
  'assets/gs2024-3.jpg',
  'assets/gs2024-4.jpg',      // 2024 特写
  'assets/gs2025-1.jpg',      // 2025 公式照（微博，白礼服+皇冠）
  'assets/gs2025-2.jpg',      // 2025 特写
  'assets/gs2025-3.jpg',
  'assets/gs2025-4.jpg',
  'assets/member-gs1.jpg',    // 2026 官网公式照 1
  'assets/member-gs2.jpg',    // 2026 官网公式照 2
  'assets/member-gs4.jpg',    // 2026 官网公式照 3
  'assets/avatar.png',        // 头部头像（透明底抠图）
  'assets/avatar-round.png',  // 网站图标 / apple-touch-icon
  'assets/cat-head.png',     // ⑳ 云养面包入口图标（q 版大头吐舌头，透明底 PNG）
  'data/meta.json', // 仅 0.5KB：前端用它取数据版本号，决定是否复用缓存的大文件
  'data/archive.js',
  'data/social-media.js', // 社媒美图（小号 @忘记自己是鱼_ 本人媒体帖），前端经 Worker 图片代理取图
  'data/performance-cuts.js', // 公演 cut（微博 7794095795 切片），由 app.js 渲染到「公演cut」子标签
  'data/live-cuts.js', // 直播切片 / 直播回放（B站 忘记自己是猪、Chzhnh 两个号的投稿）
  // —— 以下为 2026-09-23 新增（「我的」档案卡 + 「行程」栏 + 候选功能）——
  'css/demo.css', // 档案卡 / 行程 / 候选功能样式（新 index.html 会加载它）
  'js/schedule.js',           // 行程快照：微博应援会「本周行程」
  'js/theater-schedule.js',   // 行程快照：星梦剧院 NIII / 全团联合安排
  'js/bili-cuts.js',          // 她的公演 cut（B站合集 season 4752040）
  'js/demo-features.js',      // 候选功能：收藏码 / 搜索筛选 / 分享卡 / 随机考古 / 热力图 / 开播提醒
  'js/songs.js',              // 🎵 曲目：按公演场次(liveId)组织的真曲目清单（window.__SONGS__）
  'js/music-works.js',        // 🎵 音乐作品：她署名参与的发行曲（window.__MUSIC_WORKS__，2026-10-14 新增）
  'js/her-album.js',          // 📷 口袋相册：她在口袋48 房间发的照片（window.__HER_ALBUM__，2026-10-14 新增）
  'assets/member-gs3.jpg',    // 2026 官网公式照（补齐，原先漏了）
  'og.png',                   // 分享卡片（og:image / twitter:image，1200×630，走根目录短链接）
  // —— 2026-09-27 新增：Web Push 推送（🔔 通知设置）+ 添加到主屏幕（🐟 一只鱼鱼）——
  // 🔴 这三个漏了就是「页面有按钮、推送却永远注册不上」，因为 sw.js / manifest 会 404。
  'sw.js',                    // 推送 Service Worker（只收推送 + 点通知跳转，**不缓存任何东西**）
  'manifest.webmanifest',     // 安卓「添加到主屏幕」读它（图标 🐟 / 名称「一只鱼鱼」）
  'assets/icon-fish-180.png', // iOS 主屏幕图标（apple-touch-icon，🐟）
  'assets/icon-fish-192.png', // 安卓主屏幕图标
  'assets/icon-fish-512.png',
  'assets/icon-fish-maskable-512.png',
  // —— 2026-10-27 新增：按天看「这一天」（首页工具栏 📆 按天看 → day.html）——
  // 🔴 三个漏一个就是「按钮点了 404 / 页面样式裸奔 / 一直转圈读取中」。
  'day.html',
  'css/day.css',
  'js/day.js',
  // —— 2026-10-30 新增：⑱ 11.28 首场定制公演倒计时条 + 票根（摆在 tabs 之上）——
  // 🔴 漏了就是「首页顶部什么都没有」，而且不会报错（脚本 404 静默失败）。
  'js/milestone.js',
  // —— 2026-11-02 新增：抽票根 B 套「微博美图」8 款的底图（本机 canvas 合成，必须同源）——
  // 🔴 漏一张就是「抽到那款是一张没有照片的空票」，也不报错。
  'assets/wb-night.jpg',
  'assets/wb-red.jpg',
  'assets/wb-spot.jpg',
  'assets/wb-warm.jpg',
  'assets/wb-film.jpg',
  'assets/wb-city.jpg',
  'assets/wb-ink.jpg',
  'assets/wb-silver.jpg',
  // —— 2026-11-02 新增：抽票根「动态款」4 段视频（该站 B 站/微博 focus 直拍，
  //    720×316 循环 10 秒）+ 4 张封面（视频播不出来时兜底）+ 4 段全屏 16 秒版。
  // 🔴 漏一个就是「票根只有文字层、或者点看点全屏黑屏」，而且不报错。
  'assets/mv-red30.mp4',
  'assets/mv-red30-full.mp4',
  'assets/mv-red30.jpg',
  'assets/mv-choco.mp4',
  'assets/mv-choco-full.mp4',
  'assets/mv-choco.jpg',
  'assets/mv-shirt.mp4',
  'assets/mv-shirt-full.mp4',
  'assets/mv-shirt.jpg',
  'assets/mv-next18.mp4',
  'assets/mv-next18-full.mp4',
  'assets/mv-next18.jpg',
  'assets/skin-mvp.jpg',      // 2025年度MVP定制公演海报（照片皮肤默认背景图）
  'assets/stage-mvp.jpg',     // 舞台纪念页背景图（复用 MVP 海报）
  // —— 2026-11-24：11.28 花絮（王语晨微博 61 秒），点「花絮现场」徽标直接播
  //    720p 版（1140×720）供闪卡截帧用；旧 760×480 版留作兜底
  'assets/fluff-1128-720.mp4',
  'assets/fluff-1128.mp4',
  'assets/fluff-1128.jpg',
  // —— 2026-11-24：GNZ48 官方发的同场拍摄花絮（微博 32 秒），花絮弹窗第 2 条
  'assets/fluff-gnz-720.mp4',
  'assets/fluff-gnz.jpg',
  // —— 2026-11-26：GNZ48 官方发的公演采访（微博 5369518362199284，71 秒），花絮弹窗第 3 条
  'assets/fluff-int-720.mp4',
  'assets/fluff-int.jpg',
  // —— 2026-11-29：全景 FO（@爱在黎明前_王语晨 11.28 现场 20 首横屏全场直拍）
  //    视频不进仓库（87 分钟 / 560MB），放 R2 的 stage-fo/，由 worker /api/fo 直出；
  //    这里只搬那份几百字节的清单。
  'data/stage-focus.js'
];

// 整目录复制：口袋表情图（105 张 gif，共 ~300KB），逐个列白名单不现实
const dirs = [
  'assets/emoji',
  'cards/photos', // 生写小卡图鉴实物照（19 张 ~6.7MB，「生写小卡」子标签用）
  'assets/sticker', // 饭制表情包微信版（51 张 240×240 / 单张 ≤500KB，「饭制表情包」子标签用）
  'day', // 「这一天」按天数据：index.json（日期→各类条数）+ 49 个月文件（约 1.7MB），按月按需加载
  'audio' // 舞台页背景音乐（换歌就换文件名，不用改这里；旧文件记得删）
];

let total = 0;
for (const f of files) {
  const size = cp(f);
  total += size;
  console.log(`  ${f.padEnd(22)} ${(size / 1024).toFixed(1)} KB`);
}

// 给静态资源加版本号查询串，避免浏览器/CDN 缓存住旧文件导致页面“点了没内容”。
// 只在 dist/（HTTP 部署）上加；site/ 需支持 file:// 直接打开，file:// 下带查询串会取不到文件。
const VERSION = Date.now();
const htmlPath = join(DIST, 'index.html');
const html = readFileSync(htmlPath, 'utf8');
const bumped = html.replace(
  /(href|src)="(\.\/(?:css|js|vendor|data|assets)\/[^"]+\.(?:css|js|png|jpe?g|webp|svg|ico))"/g,
  (_m, attr, url) => `${attr}="${url}?v=${VERSION}"`
);
writeFileSync(htmlPath, bumped);
for (const d of dirs) {
  const { n, bytes } = cpDir(d);
  total += bytes;
  console.log(`  ${(d + '/').padEnd(22)} ${n} 个文件 ${(bytes / 1024).toFixed(1)} KB`);
}

console.log(`\n  缓存版本号 v=${VERSION}`);

console.log(`\n✓ 发布目录就绪：${DIST}`);
console.log(`  总计 ${(total / 1048576).toFixed(2)} MB（原始 site/ 含全量存档约 13MB）`);
