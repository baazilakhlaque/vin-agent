import os
import json
from google_auth_oauthlib.flow import InstalledAppFlow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

# Gmail API scopes
SCOPES = [
    'https://www.googleapis.com/auth/gmail.compose',
    'https://www.googleapis.com/auth/gmail.send',
    'https://www.googleapis.com/auth/calendar.events'
]

def setup_oauth():
    """Set up Google OAuth credentials using credentials.json"""
    print("Setting up Google OAuth credentials...")
    
    # Check if credentials.json exists
    if not os.path.exists('.config/vin-agent/credentials.json'):
        print("Error: credentials.json not found!")
        print("Please make sure your credentials.json file is in the project directory.")
        return False
    
    try:
        # Load credentials from your credentials.json file
        flow = InstalledAppFlow.from_client_secrets_file('.config/vin-agent/credentials.json', SCOPES)
        creds = flow.run_local_server(port=0)
        
        # Save the credentials for the next run
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
        
        print("OAuth setup successful! Credentials saved to token.json")
        print("You can now use the MCP server with Gmail and Calendar APIs.")
        return True
        
    except Exception as e:
        print(f"OAuth setup failed: {str(e)}")
        return False

if __name__ == '__main__':
    setup_oauth()