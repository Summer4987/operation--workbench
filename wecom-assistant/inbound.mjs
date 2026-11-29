import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import crypto from 'node:crypto';
import ExcelJS from 'exceljs';

const normalize = s => String(s ?? '').normalize('NFKC').toLowerCase().replace(/\s+/g, '').replace(/西蓝花/g, '西兰花');
const cleanName = s => normalize(s).replace(/^熊小小(?:牛排饭)?[-－]?/, '').replace(/[（(]冻[）)]|冷冻/g, '').replace(/冻$/, '');
const text = cell => String(cell?.text ?? cell?.value ?? '').trim();
export const INBOUND_HEADERS = ['预计入库日期','库存地点','供应商编码','供应商名称','商品编码','商品名称','物料规格','储存方式','到货数量','单位'];

export function inboundTemplate(config) {
  if(config.WECOM_INBOUND_RUNTIME_TEMPLATE)return config.WECOM_INBOUND_RUNTIME_TEMPLATE;
  return config.WECOM_INBOUND_TEMPLATE || path.join(os.homedir(), 'Desktop/熊小小/易代仓预约.xlsx');
}

export async function readInboundTemplate(config) {
  const source = inboundTemplate(config);
  if (!fs.existsSync(source)) throw Error('入库模板不存在，请检查Mac mini上的易代仓预约.xlsx');
  const book = new ExcelJS.Workbook();
  await book.xlsx.readFile(source);
  const sheet = book.getWorksheet('Sheet1') || book.worksheets[0];
  const columns = {};
  sheet.getRow(1).eachCell((c, n) => { columns[text(c)] = n; });
  const missing = INBOUND_HEADERS.filter(h => !columns[h]);
  if (missing.length) throw Error('入库模板缺少字段：' + missing.join('、'));
  const dictionary = book.getWorksheet('Sheet2');
  if (!dictionary) throw Error('入库模板缺少Sheet2商品字典');
  let headerRow = 0, headers = {};
  for (let n=1;n<=Math.min(dictionary.rowCount,20);n++) {
    const map = {};
    dictionary.getRow(n).eachCell((c,i) => { map[text(c)] = i; });
    if (map['项目'] && map['编码']) { headerRow=n;headers=map;break; }
  }
  if (!headerRow) throw Error('入库模板商品字典字段不完整');
  const catalog = [];
  for (let n=headerRow+1;n<=dictionary.rowCount;n++) {
    const row=dictionary.getRow(n);
    const get=h=>headers[h]?text(row.getCell(headers[h])):'';
    if (get('编码') && get('项目')) catalog.push({sku:get('编码'),name:get('项目'),spec:get('箱规')||get('物料规格'),storage:get('存储方式'),unit:get('单位')});
  }
  if (!catalog.length) throw Error('入库模板商品字典为空');
  return {book,sheet,columns,catalog};
}

const skuAliases = {
  LDXXX0001: ['牛五花', '牛五花牛排'],
  LDXXX0002: ['三文鱼', '三文鱼块'],
  LDXXX0003: ['鸡胸', '鸡胸肉', '腌制鸡胸'],
  LDXXX0004: ['鸡腿', '鸡腿肉', '手枪腿', '腌制鸡腿'],
  LDXXX0007: ['虾仁', '青虾仁', '冷冻虾仁'],
  LDXXX0008: ['拌鱼汁', '拌鱼酱', '冻拌鱼汁', '箱装拌鱼汁', '拌鱼汁10kg'],
  LDXXX009: ['拌鱼汁', '拌鱼汁桶装', '桶装拌鱼汁', '拌鱼汁(桶装)', '拌鱼汁20kg'],
  LDXXX00010: ['板腱', '板腱牛排'],
  CWXXX0002: ['双椒酱', '双椒酱箱装', '箱装双椒酱'],
  CWXXX0009: ['双椒酱', '双椒酱桶装', '桶装双椒酱'],
  CWXXX0003: ['寿司调味汁', '箱装寿司调味汁'],
  CWXXX0008: ['寿司调味汁', '寿司调味汁桶装', '桶装寿司调味汁'],
};

function productAliases(product) {
  const aliases = new Set([normalize(product.sku),normalize(product.name),cleanName(product.name)]);
  for (const alias of skuAliases[product.sku] || []) aliases.add(normalize(alias));
  return [...aliases].filter(s=>s.length>=2);
}

export function matchInboundProduct(catalog, query) {
  const q=cleanName(query);
  if(q.length<2) throw Error('入库商品名过短，请写完整名称或商品编码');
  const written = normalize(query);
  const byCode = catalog.find(p => normalize(p.sku) === written);
  if (byCode) return byCode;
  const fullNames = catalog.filter(p => normalize(p.name) === written);
  const exact=fullNames.length?fullNames:catalog.filter(p=>productAliases(p).includes(q));
  const candidates=exact.length?exact:catalog.filter(p=>productAliases(p).some(a=>a.includes(q)));
  if (candidates.length===1) return candidates[0];
  if (candidates.length>1) throw Error('入库商品“'+query+'”有多个匹配，请明确：'+candidates.slice(0,6).map(p=>p.name).join('、'));
  throw Error('入库商品“'+query+'”不在模板字典中，请提供准确品名或商品编码');
}

function validDate(value) {
  const date=new Date(value+'T00:00:00Z');
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || !Number.isFinite(date.getTime()) || date.toISOString().slice(0,10)!==value) throw Error('入库日期无效，请按YYYY-MM-DD填写');
  return value;
}

const inboundDatePattern = /(?<full>\d{4})[-/.年](?<month>\d{1,2})[-/.月](?<day>\d{1,2})日?|(?<!\d)(?<shortMonth>\d{1,2})月(?<shortDay>\d{1,2})日?|(?<relative>今天|明天|后天)|(?<week>本|这|下下|下)(?:周|星期|礼拜)(?<weekday>[一二三四五六日天])/g;

export function inboundDate(raw, today) {
  const base = new Date(validDate(today) + 'T00:00:00Z');
  const dates = new Set();
  for (const {groups: date} of raw.matchAll(inboundDatePattern)) {
    if (date.full || date.shortMonth) {
      const year = date.full || today.slice(0, 4);
      const month = (date.month || date.shortMonth).padStart(2, '0');
      const day = (date.day || date.shortDay).padStart(2, '0');
      dates.add(validDate(`${year}-${month}-${day}`));
      continue;
    }
    const fromToday = date.relative
      ? ['今天', '明天', '后天'].indexOf(date.relative)
      : ({本: 0, 这: 0, 下: 7, 下下: 14}[date.week]
        + '一二三四五六日'.indexOf(date.weekday.replace('天', '日')) + 1
        - (base.getUTCDay() || 7));
    const resolved = new Date(base);
    resolved.setUTCDate(base.getUTCDate() + fromToday);
    dates.add(resolved.toISOString().slice(0, 10));
  }
  if (dates.size > 1) throw Error('入库日期有多批，请按不同日期分开发送');
  return dates.values().next().value ?? today;
}

function chineseNumber(word){
  const digits={'零':0,'〇':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9};
  let sum=0,part=0,value=0;
  for(const c of word){
    if(c in digits)value=digits[c];
    else if(c==='万'){sum+=(part+value)*10000;part=0;value=0;}
    else {part+=(value||1)*({'十':10,'百':100,'千':1000}[c]||0);value=0;}
  }
  return sum+part+value;
}

function inboundItems(raw, catalog, strict) {
  const removeInstructions=s=>s.replace(/(?:生成|制作|做|发|给我|一份|一个|请|帮我|表格|表|预约|预计|入库|成都易代仓|易代仓|excel|文件|附件|到货|日期|时间|品名|数量|商品|[:。!?])/g,'').trim().replace(/^(?:以及|和|及)/,'').trim();
  const body=raw.replace(inboundDatePattern,'').normalize('NFKC').toLowerCase()
    // The warehouse includes these two package weights in the product names.
    .replace(/拌鱼汁\s*(10|20)\s*kg\s*(?=\(冻\)|\d|[零〇一二两三四五六七八九十百千万])/g,
      (_, weight) => weight === '10' ? '箱装拌鱼汁 ' : '桶装拌鱼汁 ');
  const items=[];
  for(const segment of body.split(/[\n，,；;、]/)){
    if(!removeInstructions(segment))continue;
    let previousEnd=0;
    for(const match of segment.matchAll(/(?<![\w./+-])(?:(\d+(?:\.\d+)?)(?![\d./)]|e[+-]?\d)\s*(公斤|千克|kg|件|箱|袋|个|斤|瓶|包|桶|盒|吨)?|([零〇一二两三四五六七八九十百千万]+)\s*(公斤|千克|kg|件|箱|袋|个|斤|瓶|包|桶|盒|吨))/gu)){
      const name=removeInstructions(segment.slice(previousEnd,match.index));
      previousEnd=match.index+match[0].length;
      // A bare number may belong to an SKU, a specification or a follow-up instruction.
      if(!name){if(strict)return null;continue;}
      let product;
      try { product=matchInboundProduct(catalog,name); }
      catch(error) { if(strict)throw error; continue; }
      const quantity=match[1]?Number(match[1]):chineseNumber(match[3]);
      const unit=match[2]||match[4]||undefined;
      items.push({product:product.sku,quantity,...(unit?{unit}: {})});
    }
    if(strict&&removeInstructions(segment.slice(previousEnd)))return null;
  }
  return items;
}

// Clear reservation requests do not require a network round trip to an LLM.
export function parseDirectInbound(raw,catalog,today){
  if(!/入库|易代仓/.test(raw)||/不要|不入库|不是|取消|撤销|改成|改为|修改|删除|增加|减少|追加|查阅|查询|记录|统计/.test(raw))return null;
  const date=inboundDate(raw,today);
  const items=inboundItems(raw,catalog,true);
  if(!items?.length)return null;
  return {inbound_date:date,items};
}

export async function createInbound(args, raw, config, root, today) {
  if (!Array.isArray(args.items)||!args.items.length||args.items.length>100) throw Error('入库表需要1至100项商品');
  const loaded=await readInboundTemplate(config);
  const date=inboundDate(raw,today);
  if(args.inbound_date && args.inbound_date!==date) throw Error('入库日期与原文不一致，请确认预计入库日期');
  const warehouse=args.warehouse||'成都易代仓';
  if(warehouse!=='成都易代仓'&&!raw.includes(warehouse)) throw Error('入库仓库必须来自你的原文');
  const statedItems=inboundItems(raw,loaded.catalog,false);
  const records=args.items.map(item=>{
    const product=matchInboundProduct(loaded.catalog,item.product);
    const qty=item.quantity;
    if(typeof qty!=='number'||!Number.isFinite(qty)||qty<=0||qty>10000000) throw Error('入库数量须为明确的正数，请核对“'+item.product+'”');
    const evidence=statedItems.filter(stated=>stated.product===product.sku&&stated.quantity===qty);
    if(!evidence.length) throw Error('入库商品与数量无法从同一条原文核对，请按“品名 数量 单位”逐项发送');
    const suppliedUnits=[...new Set(evidence.map(stated=>stated.unit).filter(Boolean))];
    if(suppliedUnits.length>1)throw Error('入库同一商品数量对应多个单位，请分行明确');
    const unit=item.unit||suppliedUnits[0]||product.unit;
    if(!unit||unit.length>8) throw Error('入库单位不明确，请补充单位');
    if(item.unit&&!suppliedUnits.includes(normalize(unit))) throw Error('入库单位与原文不一致，请核对');
    return {'预计入库日期':new Date(date+'T00:00:00Z'),'库存地点':warehouse,'供应商编码':null,'供应商名称':null,'商品编码':product.sku,'商品名称':product.name,'物料规格':product.spec,'储存方式':product.storage,'到货数量':qty,'单位':unit};
  });
  const {book,sheet,columns}=loaded;
  // A new reservation contains only this request; the original workbook is never changed.
  const styles=INBOUND_HEADERS.map(h=>structuredClone(sheet.getRow(2).getCell(columns[h]).style));
  for(let n=2;n<=sheet.rowCount;n++)for(const h of INBOUND_HEADERS)sheet.getRow(n).getCell(columns[h]).value=null;
  records.forEach((record,index)=>{
    for(const [i,h] of INBOUND_HEADERS.entries()){
      const cell=sheet.getRow(index+2).getCell(columns[h]);cell.style=structuredClone(styles[i]);cell.value=record[h];
      if(h==='预计入库日期')cell.numFmt='yyyy-mm-dd';
    }
  });
  const out=path.join(root,'outbox');fs.mkdirSync(out,{recursive:true,mode:0o700});
  const file=path.join(out,`易代仓入库预约_${date}_${crypto.randomUUID().slice(0,8)}.xlsx`);
  await book.xlsx.writeFile(file);fs.chmodSync(file,0o600);
  return {file,inbound_date:date,warehouse,line_count:records.length,items:records.map(r=>({sku:r['商品编码'],name:r['商品名称'],quantity:r['到货数量'],unit:r['单位']})),note:'生成独立预约文件，仅包含本次入库内容；未登记实际库存。未写日期默认今天，未写仓库默认成都易代仓，缺省单位使用模板字典单位，未做单位换算。'};
}
