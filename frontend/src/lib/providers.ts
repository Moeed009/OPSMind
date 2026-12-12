const PROVIDER_LABELS: Record<string, string> = {
  gmail: 'Gmail',
  google_drive: 'Google Drive',
  google_calendar: 'Google Calendar',
  google_sheets: 'Google Sheets',
  sheets: 'Google Sheets',
  slack: 'Slack',
  hubspot: 'HubSpot',
  zoho_books: 'Zoho Books',
  linkedin: 'LinkedIn',
  facebook: 'Facebook',
  instagram: 'Instagram',
};

export function formatProvider(provider: string): string {
  return (
    PROVIDER_LABELS[provider.toLowerCase()] ??
    provider.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
  );
}
