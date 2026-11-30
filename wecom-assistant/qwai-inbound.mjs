// Generate one reservation for the paired QWAI owner's private reply.
import {readFile} from 'node:fs/promises';
import path from 'node:path';
import {createInbound, parseDirectInbound, readInboundTemplate} from './inbound.mjs';

const {text, outDir, template} = JSON.parse(await readFile('/dev/stdin', 'utf8'));
const config = {WECOM_INBOUND_RUNTIME_TEMPLATE: template};
const today = new Intl.DateTimeFormat('sv-SE', {timeZone: 'Asia/Shanghai'}).format(new Date());
const {catalog} = await readInboundTemplate(config);

try {
  const request = parseDirectInbound(text, catalog, today);
  if (!request) {
    console.log(JSON.stringify({error: '请把日期、品名、数量和单位放在同一条消息里，每项用逗号或换行隔开。'}));
  } else {
    const result = await createInbound(request, text, config, outDir, today);
    console.log(JSON.stringify({filename: path.basename(result.file)}));
  }
} catch (error) {
  const detail = error instanceof Error ? error.message : '';
  const needsInput = /^(?:未找到|未知|商品|入库|日期|无法区分|多批|请)/u.test(detail);
  if (!needsInput) throw error;
  console.log(JSON.stringify({error: detail}));
}
