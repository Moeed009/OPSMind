export type ActionFieldKind = 'text' | 'textarea' | 'list' | 'emails';

export interface ActionField {
  key: string;
  label: string;
  kind: ActionFieldKind;
  hint?: string;
  placeholder?: string;
  aliases?: string[];
}

export type ActionParams = Record<string, unknown>;

const text = (key: string, label: string, extra: Partial<ActionField> = {}): ActionField => ({
  key,
  label,
  kind: 'text',
  ...extra,
});

const EMAIL_FIELDS: ActionField[] = [
  text('to', 'To', { hint: 'Used only when the trigger has no recipient.' }),
  text('subject', 'Subject', { hint: 'Used only when the trigger has no subject.' }),
  { key: 'body', label: 'Message', kind: 'textarea', aliases: ['message'] },
];

const FIELDS: Record<string, ActionField[]> = {
  'gmail.send_reply': EMAIL_FIELDS,
  'gmail.send_email': EMAIL_FIELDS,
  'slack.post_message': [
    text('channel', 'Channel', { placeholder: '#support' }),
    { key: 'message', label: 'Message', kind: 'textarea', aliases: ['body'] },
  ],
  'hubspot.create_ticket': [
    text('subject', 'Subject'),
    { key: 'content', label: 'Details', kind: 'textarea', aliases: ['description'] },
    text('stage', 'Pipeline stage ID', { placeholder: '1' }),
    text('priority', 'Priority', { placeholder: 'LOW, MEDIUM or HIGH' }),
  ],
  'hubspot.update_ticket': [
    text('ticket_id', 'Ticket ID (required)'),
    text('subject', 'Subject'),
    { key: 'content', label: 'Details', kind: 'textarea' },
    text('hs_pipeline_stage', 'Pipeline stage ID'),
    text('hs_ticket_priority', 'Priority', { placeholder: 'LOW, MEDIUM or HIGH' }),
  ],
  'hubspot.create_contact': [
    text('email', 'Email (required)'),
    text('firstname', 'First name'),
    text('lastname', 'Last name'),
    text('company', 'Company'),
  ],
  'zoho_books.create_bill': [
    text('vendor_name', 'Vendor name'),
    text('vendor_id', 'Vendor ID (numeric)'),
    text('bill_number', 'Bill number', { aliases: ['invoice_number'] }),
    text('total_amount', 'Total amount'),
    text('date', 'Bill date', { placeholder: 'YYYY-MM-DD' }),
    text('due_date', 'Due date', { placeholder: 'YYYY-MM-DD' }),
    text('description', 'Line description'),
  ],
  'google_calendar.create_event': [
    text('summary', 'Title', { aliases: ['title', 'body'] }),
    { key: 'description', label: 'Description', kind: 'textarea' },
    text('start_time', 'Start', {
      placeholder: '2027-01-15T15:00:00Z',
      hint: 'ISO date and time. Set the end too. Defaults to tomorrow, 15:00 UTC.',
      aliases: ['start_datetime'],
    }),
    text('end_time', 'End', {
      placeholder: '2027-01-15T15:30:00Z',
      hint: 'Accounts connected through Composio always book 30 minutes.',
    }),
    { key: 'attendees', label: 'Attendee emails (comma-separated)', kind: 'emails' },
  ],
  'google_drive.upload_file': [
    text('name', 'File name', { placeholder: 'document.txt', aliases: ['filename'] }),
    { key: 'content', label: 'File content', kind: 'textarea' },
    text('folder_id', 'Folder ID'),
  ],
  'sheets.append_row': [
    text('spreadsheet_id', 'Spreadsheet ID (required)'),
    text('worksheet_name', 'Worksheet name', { placeholder: 'Sheet1', aliases: ['sheet_name'] }),
    { key: 'values', label: 'Row values (comma-separated)', kind: 'list', aliases: ['row'] },
  ],
  'linkedin.create_post': [
    { key: 'text', label: 'Post content', kind: 'textarea', aliases: ['commentary', 'body'] },
    text('visibility', 'Visibility', { placeholder: 'PUBLIC', hint: 'PUBLIC or CONNECTIONS' }),
    text('author', 'Author URN (optional)', { hint: 'Auto-resolved from connected LinkedIn profile when empty.' }),
  ],
  'facebook.create_post': [
    { key: 'message', label: 'Post message / video caption', kind: 'textarea', aliases: ['text', 'body'] },
    text('post_type', 'Post type', { placeholder: 'video', hint: 'Use "video" for AI-generated video post, or "text" for plain post.' }),
    text('video_url', 'Video URL (optional)', { placeholder: 'Leave empty to auto-generate AI 9:16 video' }),
    text('page_id', 'Facebook Page ID (optional)', { hint: 'Auto-resolved from your first managed Page when empty.' }),
  ],
  'instagram.create_post': [
    { key: 'caption', label: 'Reel / post caption', kind: 'textarea', aliases: ['text', 'body'] },
    text('media_type', 'Media type', { placeholder: 'REELS', hint: 'REELS (auto-generates AI 9:16 video) or IMAGE.' }),
    text('video_url', 'Video URL (optional)', { placeholder: 'Leave empty to auto-generate AI 9:16 Reel' }),
    text('image_url', 'Public image URL (for IMAGE mode)', { placeholder: 'https://.../post.jpg' }),
    text('ig_user_id', 'Instagram Business ID (optional)', { hint: 'Auto-resolved from connected account when empty.' }),
  ],
};

const FALLBACK: ActionField[] = [
  { key: 'body', label: 'Message', kind: 'textarea', aliases: ['message'] },
];

export function actionFields(action: string | undefined): ActionField[] {
  return FIELDS[action ?? ''] ?? FALLBACK;
}

function rawValue(params: ActionParams, field: ActionField): unknown {
  for (const key of [field.key, ...(field.aliases ?? [])]) {
    const value = params[key];
    if (value !== undefined && value !== null && value !== '') return value;
  }
  return undefined;
}

function scalarText(value: unknown): string | null {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return null;
}

export function readActionField(params: ActionParams, field: ActionField): string | null {
  const value = rawValue(params, field);
  if (value === undefined) return '';
  if (!Array.isArray(value)) return scalarText(value);
  if (field.kind !== 'list' && field.kind !== 'emails') return null;
  const parts: string[] = [];
  for (const item of value) {
    const isEmailOnly =
      field.kind === 'emails' &&
      typeof item === 'object' &&
      item !== null &&
      Object.keys(item).join() === 'email';
    const part = scalarText(isEmailOnly ? (item as { email: unknown }).email : item);
    if (part === null) return null;
    parts.push(part);
  }
  return parts.join(',');
}

export function writeActionField(
  params: ActionParams,
  field: ActionField,
  value: string,
): ActionParams {
  const next = { ...params };
  for (const alias of field.aliases ?? []) delete next[alias];
  if (value === '') delete next[field.key];
  else if (field.kind === 'list') next[field.key] = value.split(',');
  else if (field.kind === 'emails') {
    next[field.key] = value.split(',').map((email) => ({ email }));
  } else next[field.key] = value;
  return next;
}

export function tidyListText(field: ActionField, value: string): string {
  const parts = value.split(',').map((part) => part.trim());
  return (field.kind === 'emails' ? parts.filter(Boolean) : parts).join(',');
}

export function paramsForAction(
  params: ActionParams,
  from: string | undefined,
  to: string,
): ActionParams {
  const names = (fields: ActionField[]) => fields.flatMap((f) => [f.key, ...(f.aliases ?? [])]);
  const keep = new Set(names(actionFields(to)));
  const drop = new Set(names(actionFields(from)).filter((key) => !keep.has(key)));
  return Object.fromEntries(Object.entries(params).filter(([key]) => !drop.has(key)));
}
