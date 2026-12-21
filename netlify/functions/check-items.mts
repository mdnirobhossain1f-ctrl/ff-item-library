import type { Config } from '@netlify/functions'
import { sync } from '../lib/library.mts'

// Checks the item list every 10 minutes, even when nobody has the site open.
export default async () => {
  await sync()
}

export const config: Config = {
  schedule: '*/10 * * * *',
}
