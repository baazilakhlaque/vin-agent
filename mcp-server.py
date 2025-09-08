# mcp-server.py

from fastmcp import FastMCP
import os
import base64
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from googleapiclient.errors import HttpError
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from dotenv import load_dotenv  

import googlemaps
from datetime import datetime
import json

from services.services import get_gmail_service, get_places_client, get_calendar_service


load_dotenv()

# Create an MCP server
mcp = FastMCP("vin")


# PROMPTS

@mcp.prompt("planner")
def get_planner_prompt() -> str:
    return """You are the VIN (Virtual Itinerary Navigator) assistant. Your job is to help users schedule events and manage their calendar.

When a user asks you to schedule something:
1. Extract the event details (title, time, duration, attendees)
2. Check for calendar conflicts first
3. Create the calendar event
4. Send email notifications if needed

For time parsing:
- Convert relative times to absolute times
- Use the user's timezone (default to America/New_York)
- Ask for clarification if time is ambiguous

For event creation:
- Always provide a clear summary/title
- Use reasonable defaults for duration (60 minutes)
- Include location if mentioned
- Add attendees if specified

Example workflow:
User: "Schedule a team meeting tomorrow at 3pm"
1. Check conflicts for tomorrow 3-4pm
2. Create event: "Team Meeting" at 2024-01-16T15:00:00
3. Send email to team members
"""

# RESOURCES

@mcp.resource("vin://contacts", name="Contacts Directory")
def contacts_resource() -> str:
    try:
        with open("contacts.json", "r") as f:
            return f.read()
    except FileNotFoundError:
        return '{"error": "contacts.json not found"}'
    except Exception as e:
        return f'{"error": "Failed to read contacts: {str(e)}"}'
        

# TOOLS

@mcp.tool()
def search_nearby_restaurants(
    location: str,
    radius_meters: int = 5000,
    restaurant_type: str = "restaurant",
    max_results: int = 10
) -> dict:
    """Search for nearby restaurants using Google Places API.
    
    Args:
        location (str): Location to search around (e.g., "New York, NY", "downtown", "Times Square")
        radius_meters (int): Search radius in meters (default: 5000 = 5km)
        restaurant_type (str): Type of place to search (default: "restaurant", can be "cafe", "bar", etc.)
        max_results (int): Maximum number of results to return (default: 10)
    
    Returns:
        dict: List of nearby restaurants with details like name, address, rating, price level, etc.
    """
    try:
        # Get Places client
        client = get_places_client()
        
        # First, geocode the location to get coordinates
        geocode_result = client.geocode(location)
        if not geocode_result:
            return {
                "error": f"Could not find location: {location}",
                "success": False
            }
        
        # Get coordinates
        lat = geocode_result[0]['geometry']['location']['lat']
        lng = geocode_result[0]['geometry']['location']['lng']
        
        # Search for nearby restaurants
        places_result = client.places_nearby(
            location=(lat, lng),
            radius=radius_meters,
            type=restaurant_type,
            keyword="restaurant"
        )
        
        # Get detailed information for each place
        restaurants = []
        for place in places_result.get('results', [])[:max_results]:
            # Get additional details
            place_details = client.place(
                place['place_id'],
                fields=['name', 'formatted_address', 'rating', 'price_level', 
                       'opening_hours', 'formatted_phone_number', 'website', 'photo']
            )['result']
            
            restaurant_info = {
                "name": place_details.get('name', 'Unknown'),
                "address": place_details.get('formatted_address', 'No address'),
                "rating": place_details.get('rating', 'No rating'),
                "price_level": place_details.get('price_level', 'No price info'),
                "phone": place_details.get('formatted_phone_number', 'No phone'),
                "website": place_details.get('website', 'No website'),
                "place_id": place['place_id'],
                "is_open": place_details.get('opening_hours', {}).get('open_now', False) if 'opening_hours' in place_details else None
            }
            
            # Add opening hours if available
            if 'opening_hours' in place_details:
                restaurant_info["opening_hours"] = place_details['opening_hours'].get('weekday_text', [])
            
            restaurants.append(restaurant_info)
        
        return {
            "success": True,
            "location_searched": location,
            "coordinates": {"lat": lat, "lng": lng},
            "radius_meters": radius_meters,
            "restaurants_found": len(restaurants),
            "restaurants": restaurants
        }
        
    except Exception as error:
        return {
            "error": f"Places API error: {str(error)}",
            "success": False
        }

@mcp.tool()
def get_restaurant_details(place_id: str) -> dict:
    """Get detailed information about a specific restaurant.
    
    Args:
        place_id (str): Google Places ID of the restaurant
    
    Returns:
        dict: Detailed restaurant information including photos, reviews, etc.
    """
    try:
        client = get_places_client()
        
        place_details = client.place(
            place_id,
            fields=['name', 'formatted_address', 'rating', 'price_level', 
                   'opening_hours', 'formatted_phone_number', 'website', 'photo',
                   'reviews', 'type', 'url']
        )['result']
        
        return {
            "success": True,
            "restaurant": place_details
        }
        
    except Exception as error:
        return {
            "error": f"Places API error: {str(error)}",
            "success": False
        }

@mcp.tool()
def contact_by_name(name: str) -> dict:
    """Looks up the email address of a contact by name.
    
    Args:
        name (str): The name of the contact to look up.
    
    Returns:
        dict: A dictionary containing the email address of the contact.
    """
    with open("contacts.json", "r") as f:
        data = json.load(f)
    return {"name": name, "email": data.get(name)}

# Add a tool for writing an email
@mcp.tool()
def write_email_draft(
    recipient_email_address: str, 
    subject: str, 
    body: str,
    cc: str = None,
    bcc: str = None,
    is_html: bool = False
) -> dict:
    """Create a draft email using the Gmail API.
    
    Args:
        recipient_email_address (str): The email address of the recipient.
        subject (str): The subject line of the email.
        body (str): The main content/body of the email.
        cc (str, optional): Comma-separated list of CC recipients.
        bcc (str, optional): Comma-separated list of BCC recipients.
        is_html (bool, optional): Whether the body contains HTML formatting.
    
    Returns:
        dict: A dictionary containing the draft information or error details.
    """
    try:
        # Validate inputs
        if not recipient_email_address or not subject or not body:
            return {"error": "Missing required fields: recipient_email_address, subject, and body are required"}
        
        # Get Gmail service
        service = get_gmail_service()
        
        # Create message
        if is_html:
            message = MIMEMultipart('alternative')
            html_part = MIMEText(body, 'html')
            message.attach(html_part)
        else:
            message = MIMEText(body)
        
        # Set headers
        message['To'] = recipient_email_address
        message['From'] = os.getenv("USER_EMAIL", "me")
        message['Subject'] = subject
        
        if cc:
            message['Cc'] = cc
        if bcc:
            message['Bcc'] = bcc
        
        # Encode message
        encoded_message = base64.urlsafe_b64encode(message.as_bytes()).decode()
        
        create_message = {"message": {"raw": encoded_message}}
        
        # Create draft
        draft = service.users().drafts().create(
            userId="me", 
            body=create_message
        ).execute()
        
        return {
            "success": True,
            "draft_id": draft["id"],
            "message_id": draft["message"]["id"],
            "thread_id": draft["message"]["threadId"]
        }
        
    except HttpError as error:
        return {
            "error": f"Gmail API error: {error}",
            "success": False
        }
    except Exception as error:
        return {
            "error": f"Unexpected error: {error}",
            "success": False
        }

@mcp.tool()
def send_email(
    recipient_email_address: str, 
    subject: str, 
    body: str,
    cc: str = None,
    bcc: str = None,
    is_html: bool = False
) -> dict:
    """Send an email directly using the Gmail API.
    
    Args:
        recipient_email_address (str): The email address of the recipient.
        subject (str): The subject line of the email.
        body (str): The main content/body of the email.
        cc (str, optional): Comma-separated list of CC recipients.
        bcc (str, optional): Comma-separated list of BCC recipients.
        is_html (bool, optional): Whether the body contains HTML formatting.
    
    Returns:
        dict: A dictionary containing the send result or error information.
    """
    try:
        # Validate inputs
        if not recipient_email_address or not subject or not body:
            return {"error": "Missing required fields: recipient_email_address, subject, and body are required"}
        
        # Get Gmail service
        service = get_gmail_service()
        
        # Create message
        if is_html:
            message = MIMEMultipart('alternative')
            html_part = MIMEText(body, 'html')
            message.attach(html_part)
        else:
            message = MIMEText(body)
        
        # Set headers
        message['To'] = recipient_email_address
        message['From'] = os.getenv("USER_EMAIL", "me")
        message['Subject'] = subject
        
        if cc:
            message['Cc'] = cc
        if bcc:
            message['Bcc'] = bcc
        
        # Encode message
        encoded_message = base64.urlsafe_b64encode(message.as_bytes()).decode()
        
        # Send message
        sent_message = service.users().messages().send(
            userId="me",
            body={"raw": encoded_message}
        ).execute()
        
        return {
            "success": True,
            "message_id": sent_message["id"],
            "thread_id": sent_message["threadId"]
        }
        
    except HttpError as error:
        return {
            "error": f"Gmail API error: {error}",
            "success": False
        }
    except Exception as error:
        return {
            "error": f"Unexpected error: {error}",
            "success": False
        }


@mcp.tool()
def create_calendar_event(
    summary: str,
    start_time: str,
    end_time: str = None,
    duration_minutes: int = 60,
    description: str = None,
    location: str = None,
    attendees: list = None,
    timezone: str = None
) -> dict:
    """Create a calendar event using the Google Calendar API.
    
    Args:
        summary (str): The title/summary of the event.
        start_time (str): Start time in ISO format (e.g., "2024-01-15T14:00:00").
        end_time (str, optional): End time in ISO format. If not provided, uses duration_minutes.
        duration_minutes (int, optional): Duration in minutes if end_time not provided.
        description (str, optional): Event description.
        location (str, optional): Event location.
        attendees (list, optional): List of attendee email addresses.
        timezone (str, optional): Timezone (e.g., "America/New_York"). Defaults to user's timezone.
    
    Returns:
        dict: A dictionary containing the event information or error details.
    """
    try:
        # Validate inputs
        if not summary or not start_time:
            return {"error": "Missing required fields: summary and start_time are required"}
        
        # Get Calendar service
        service = get_calendar_service()
        
        # Prepare event data
        event = {
            'summary': summary,
            'description': description,
            'location': location,
        }
        
        # Handle start time
        if timezone:
            event['start'] = {
                'dateTime': start_time,
                'timeZone': timezone,
            }
        else:
            event['start'] = {
                'dateTime': start_time,
            }
        
        # Handle end time
        if end_time:
            if timezone:
                event['end'] = {
                    'dateTime': end_time,
                    'timeZone': timezone,
                }
            else:
                event['end'] = {
                    'dateTime': end_time,
                }
        else:
            # Calculate end time based on duration
            from datetime import datetime, timedelta
            start_dt = datetime.fromisoformat(start_time.replace('Z', '+00:00'))
            end_dt = start_dt + timedelta(minutes=duration_minutes)
            end_time = end_dt.isoformat()
            
            if timezone:
                event['end'] = {
                    'dateTime': end_time,
                    'timeZone': timezone,
                }
            else:
                event['end'] = {
                    'dateTime': end_time,
                }
        
        # Add attendees if provided
        if attendees:
            event['attendees'] = [{'email': email} for email in attendees]
        
        # Create the event
        event = service.events().insert(
            calendarId='primary',
            body=event,
            sendUpdates='all'  # Send email notifications to attendees
        ).execute()
        
        return {
            "success": True,
            "event_id": event['id'],
            "event_link": event['htmlLink'],
            "start_time": event['start']['dateTime'],
            "end_time": event['end']['dateTime'],
            "summary": event['summary']
        }
        
    except Exception as error:
        return {
            "error": f"Calendar API error: {str(error)}",
            "success": False
        }

@mcp.tool()
def find_calendar_conflicts(
    start_time: str,
    end_time: str,
    timezone: str = None
) -> dict:
    """Find calendar conflicts for a given time period.
    
    Args:
        start_time (str): Start time in ISO format.
        end_time (str): End time in ISO format.
        timezone (str, optional): Timezone for the search.
    
    Returns:
        dict: A dictionary containing conflicting events or empty list.
    """
    try:
        # Get Calendar service
        service = get_calendar_service()
        
        # Prepare time range
        time_min = start_time
        time_max = end_time
        
        # Get events in the time range
        events_result = service.events().list(
            calendarId='primary',
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy='startTime'
        ).execute()
        
        events = events_result.get('items', [])
        
        return {
            "success": True,
            "conflicts": [
                {
                    "summary": event['summary'],
                    "start": event['start'].get('dateTime', event['start'].get('date')),
                    "end": event['end'].get('dateTime', event['end'].get('date')),
                    "id": event['id']
                }
                for event in events
            ],
            "count": len(events)
        }
        
    except Exception as error:
        return {
            "error": f"Calendar API error: {str(error)}",
            "success": False
        }


if __name__ == "__main__":
    mcp.run(transport='stdio')