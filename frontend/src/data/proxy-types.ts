/** 当班代签页面专用类型；接口结构类型从 proxy-service 复用。 */
export type {
  Grant,
  HandoverPage,
  ProxyResult,
  Receipt,
  Signing,
  VerifyResult,
} from '@/api/proxy-service'

/** 交班页里作业日志的最小结构（字段为中文业务键，整体放宽为可索引）。 */
export type EntryRowLite = {
  id: number
  status: string
  [field: string]: string | number | boolean | null
}
